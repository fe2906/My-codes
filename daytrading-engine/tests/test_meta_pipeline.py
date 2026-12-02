"""MetaFeatureExtractor + build_training_dataset + MetaPipeline (save/load)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

xgboost = pytest.importorskip("xgboost")

from data.ingestion.types import Bar
from meta.dataset import build_training_dataset
from meta.feature_extractor import MetaFeatureExtractor
from meta.model import XGBoostMetaModel
from meta.pipeline import MetaPipeline
from meta.triple_barrier import TripleBarrierLabeler
from strategies.base import Signal, SignalType


T = "WDOA Curncy"


def _ts(t: int = 0) -> datetime:
    return datetime(2026, 5, 4, 13, 0, tzinfo=timezone.utc) + timedelta(seconds=t)


def _signal(side: SignalType, *, conf: float = 1.0, t: int = 0,
            features: dict | None = None) -> Signal:
    return Signal(strategy_id="x", timestamp=_ts(t), target_ticker=T,
                  signal=side, confidence=conf,
                  features_triggered=features or {})


def _bar(close: float, *, t: int = 0,
         high: float | None = None, low: float | None = None) -> Bar:
    h = high if high is not None else close
    l = low if low is not None else close
    return Bar(ticker=T, ts_open=_ts(t), ts_close=_ts(t),
               open=close, high=h, low=l, close=close,
               volume=10, num_events=1)


# ---------- MetaFeatureExtractor ----------

def test_extractor_basic_shape_and_values():
    ex = MetaFeatureExtractor(feature_keys=["obi", "vpin"])
    sig = _signal(SignalType.LONG, conf=0.7,
                  features={"obi": 0.4, "vpin": 0.2})
    x = ex.extract(sig)
    assert x.shape == (4,)
    assert x[0] == 0.7        # confidence
    assert x[1] == 1.0        # LONG → +1
    assert x[2] == 0.4        # obi
    assert x[3] == 0.2        # vpin


def test_extractor_short_signal_direction():
    ex = MetaFeatureExtractor(feature_keys=[])
    x = ex.extract(_signal(SignalType.SHORT))
    assert x[1] == -1.0


def test_extractor_flat_signal_direction():
    ex = MetaFeatureExtractor(feature_keys=[])
    x = ex.extract(_signal(SignalType.FLAT))
    assert x[1] == 0.0


def test_extractor_missing_keys_default_zero():
    ex = MetaFeatureExtractor(feature_keys=["abc", "xyz"])
    x = ex.extract(_signal(SignalType.LONG, features={}))
    assert x[2] == 0.0 and x[3] == 0.0


def test_extractor_handles_none_and_nan():
    ex = MetaFeatureExtractor(feature_keys=["a", "b"])
    sig = _signal(SignalType.LONG, features={"a": None, "b": float("nan")})
    x = ex.extract(sig)
    assert x[2] == 0.0 and x[3] == 0.0


def test_extractor_feature_names_order():
    ex = MetaFeatureExtractor(feature_keys=["obi", "vpin", "z"])
    assert ex.feature_names == ["confidence", "signal_direction", "obi", "vpin", "z"]


# ---------- build_training_dataset ----------

def test_dataset_shapes_and_labels():
    bars = [
        _bar(100.0, t=0),
        _bar(101.5, high=101.5, low=99.5, t=60),     # LONG t=0 → TP
        _bar(100.5, t=120),
        _bar(98.0, high=100.0, low=98.0, t=180),     # LONG t=120 → SL
    ]
    sigs = [
        _signal(SignalType.LONG, conf=0.8, t=0, features={"obi": 0.5}),
        _signal(SignalType.LONG, conf=0.4, t=120, features={"obi": 0.1}),
    ]
    ex = MetaFeatureExtractor(feature_keys=["obi"])
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=10)
    ds = build_training_dataset(sigs, {T: bars}, ex, labeler)
    assert ds.X.shape == (2, 3)
    assert (ds.y == np.array([1, 0])).all()
    assert len(ds.labeled) == 2
    assert ds.feature_names[0] == "confidence"


def test_dataset_empty_when_no_labels():
    sigs = [_signal(SignalType.LONG, t=0)]
    bars = [_bar(100.0, t=0)]   # apenas 1 bar — sem subsequent
    ex = MetaFeatureExtractor(feature_keys=[])
    ds = build_training_dataset(sigs, {T: bars}, ex, TripleBarrierLabeler())
    assert ds.X.shape == (0, 2)
    assert ds.y.shape == (0,)
    assert ds.labeled == []


# ---------- MetaPipeline ----------

def test_pipeline_predict_in_unit_range():
    rng = np.random.RandomState(0)
    X = rng.rand(40, 3)
    y = (X[:, 0] > 0.5).astype(int)
    model = XGBoostMetaModel(n_estimators=20, max_depth=2)
    model.fit(X, y)
    ex = MetaFeatureExtractor(feature_keys=["a"])  # n_features = 3
    pipeline = MetaPipeline(model=model, extractor=ex, threshold=0.6)
    sig = _signal(SignalType.LONG, conf=0.9, features={"a": 0.8})
    p = pipeline.predict_proba(sig)
    assert 0.0 <= p <= 1.0


def test_pipeline_should_execute_threshold():
    """should_execute respeita threshold."""
    rng = np.random.RandomState(1)
    pos = rng.normal(loc=2.0, scale=0.3, size=(60, 3))
    neg = rng.normal(loc=-2.0, scale=0.3, size=(60, 3))
    X = np.vstack([pos, neg])
    y = np.array([1] * 60 + [0] * 60)
    model = XGBoostMetaModel(n_estimators=40, max_depth=3)
    model.fit(X, y)
    ex = MetaFeatureExtractor(feature_keys=["a"])
    pipe = MetaPipeline(model=model, extractor=ex, threshold=0.5)
    # Sample claramente positivo.
    sig_pos = _signal(SignalType.LONG, conf=2.0, features={"a": 2.0})
    # Sample claramente negativo.
    sig_neg = _signal(SignalType.SHORT, conf=-2.0, features={"a": -2.0})
    # Threshold conservador: deve aceitar o positivo, rejeitar o negativo.
    assert pipe.should_execute(sig_pos)
    assert not pipe.should_execute(sig_neg)


def test_pipeline_save_load_roundtrip(tmp_path: Path):
    rng = np.random.RandomState(42)
    X = rng.rand(50, 4)  # 4 features = confidence + signal_dir + 2 keys
    y = (X[:, 0] > 0.5).astype(int)
    model = XGBoostMetaModel(n_estimators=25, max_depth=2)
    model.fit(X, y)
    ex = MetaFeatureExtractor(feature_keys=["obi", "vpin"])
    pipe = MetaPipeline(model=model, extractor=ex, threshold=0.65)

    save_dir = tmp_path / "meta_pipeline"
    pipe.save(save_dir)
    assert (save_dir / "model.json").exists()
    assert (save_dir / "meta.json").exists()

    loaded = MetaPipeline.load(save_dir)
    assert loaded.threshold == 0.65
    assert loaded.extractor.feature_keys == ["obi", "vpin"]

    # Mesma predição em ambos.
    sig = _signal(SignalType.LONG, conf=0.7,
                  features={"obi": 0.3, "vpin": 0.1})
    assert pipe.predict_proba(sig) == pytest.approx(loaded.predict_proba(sig),
                                                    rel=1e-5)


def test_pipeline_save_unfitted_raises(tmp_path: Path):
    pipe = MetaPipeline(model=XGBoostMetaModel(),
                        extractor=MetaFeatureExtractor(feature_keys=[]))
    with pytest.raises(RuntimeError):
        pipe.save(tmp_path / "x")


# ---------- integração com dispatch_signal ----------

def test_dispatch_with_meta_filter_blocks_low_proba():
    """Meta-modelo treinado em dataset desbalanceado para LONG; signal SHORT
    deve receber prob baixa e ser bloqueado."""
    from config.environment import ExecutionEnvironment
    from config.instruments import InstrumentSpec
    from execution.dispatch import dispatch_signal
    from execution.router import OrderRouter
    from backtest.sizer import FixedContractSizer

    # Treina modelo onde LONG (signal_direction=+1) → y=1, SHORT → y=0.
    rng = np.random.RandomState(0)
    longs = np.column_stack([
        rng.uniform(0.5, 1.0, 60), np.ones(60), rng.rand(60),
    ])
    shorts = np.column_stack([
        rng.uniform(0.5, 1.0, 60), -np.ones(60), rng.rand(60),
    ])
    X = np.vstack([longs, shorts])
    y = np.array([1] * 60 + [0] * 60)
    model = XGBoostMetaModel(n_estimators=40, max_depth=3)
    model.fit(X, y)
    ex = MetaFeatureExtractor(feature_keys=["x"])
    pipe = MetaPipeline(model=model, extractor=ex, threshold=0.5)

    spec = InstrumentSpec(
        bbg_ticker=T, contract_code_prefix="WDO", market="B3",
        point_value=10.0, tick_size_points=0.5,
        margin_pct_daytrade=0.135, flatten_before_close_min=10,
        fee_model_config={"type": "zero"},
    )
    router = OrderRouter(ExecutionEnvironment.PAPER)
    sizer = FixedContractSizer(contracts=1)

    # SHORT — modelo deve atribuir baixa prob → blocked.
    short_sig = _signal(SignalType.SHORT, conf=0.7, features={"x": 0.5})
    r = dispatch_signal(short_sig, bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer, meta_filter=pipe)
    assert r.blocked is True
    assert r.block_reason == "meta_low_proba"
    assert router.position(T) == 0

    # LONG — modelo aprova → executa.
    long_sig = _signal(SignalType.LONG, conf=0.7, features={"x": 0.5})
    r = dispatch_signal(long_sig, bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer, meta_filter=pipe)
    assert r.blocked is False
    assert r.fill is not None
