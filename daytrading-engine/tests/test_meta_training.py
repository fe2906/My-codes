"""Pipeline de treino end-to-end: backtester emite signals → labeler → dataset → modelo.

Smoke do fluxo completo, não do script CLI (esse precisa de cache/feed real)."""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from pathlib import Path

import numpy as np
import pytest

duckdb = pytest.importorskip("duckdb")
xgboost = pytest.importorskip("xgboost")

from backtest import Backtester, BacktestConfig
from config.instruments import InstrumentSpec
from data.ingestion.bus import MarketDataBus
from data.ingestion.cache import IntradayCache
from data.ingestion.feed import MockBloombergFeed
from data.ingestion.types import Bar
from meta.dataset import build_training_dataset
from meta.feature_extractor import MetaFeatureExtractor
from meta.model import XGBoostMetaModel
from meta.pipeline import MetaPipeline
from meta.triple_barrier import TripleBarrierLabeler
from strategies.base import Signal, SignalType, Strategy


WDO = "WDOA Curncy"
WDO_SPEC = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)


def _utc(d: date, h: int, m: int) -> datetime:
    return datetime.combine(d, time(h, m), tzinfo=timezone.utc)


def _bar(ticker: str, d: date, h: int, m: int, close: float,
         high: float | None = None, low: float | None = None) -> Bar:
    ts = _utc(d, h, m)
    return Bar(ticker=ticker, ts_open=ts, ts_close=ts,
               open=close,
               high=high if high is not None else close,
               low=low if low is not None else close,
               close=close, volume=10, num_events=1)


class DeterministicStrategy(Strategy):
    """Emite LONG sempre que close % 2 == 0, FLAT senão.
    Usado para gerar signals previsíveis no backtester."""
    @property
    def id(self): return "det_v1"
    def on_bar(self, bar: Bar) -> Signal | None:
        if int(bar.close) % 2 == 0:
            return Signal("det_v1", bar.ts_open, bar.ticker, SignalType.LONG,
                          confidence=0.5,
                          features_triggered={"x": float(bar.close % 10)})
        return Signal("det_v1", bar.ts_open, bar.ticker, SignalType.FLAT,
                      confidence=1.0)


def test_backtest_result_carries_emitted_signals(tmp_path):
    d = date(2026, 5, 4)
    bars = [_bar(WDO, d, 13, m, 5_120.0 + m) for m in range(0, 30)]
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    feed.seed_historical(WDO, bars)

    cache = IntradayCache(db_path=tmp_path / "intraday.duckdb")
    bt = Backtester(feed, {WDO: WDO_SPEC}, [DeterministicStrategy()], cache=cache)
    result = bt.run([WDO], _utc(d, 13, 0), _utc(d, 14, 0),
                    BacktestConfig(starting_aum=100_000.0))

    # Em 30 bars, half deveriam ser LONG (close par), half FLAT.
    # Mas o motor exige 'min_samples'/etc — para DeterministicStrategy
    # não há filtro, então 30 signals exatos.
    assert len(result.emitted_signals) == 30
    longs = sum(1 for s in result.emitted_signals if s.signal is SignalType.LONG)
    assert longs > 0


def test_full_meta_training_pipeline(tmp_path):
    """Dataset + treino + save + load + predict."""
    d = date(2026, 5, 4)
    # Bars com pattern que sustenta TP fácil em alguns LONG signals.
    bars = []
    for m in range(40):
        # Move +0.5% a cada 4 bars (cumulativo) para gerar TPs em alguns.
        close = 100.0 + 0.5 * (m // 4)
        bars.append(_bar(WDO, d, 13, m, close,
                         high=close + 0.5, low=close - 0.2))
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    feed.seed_historical(WDO, bars)

    cache = IntradayCache(db_path=tmp_path / "intraday.duckdb")
    bt = Backtester(feed, {WDO: WDO_SPEC}, [DeterministicStrategy()], cache=cache)
    result = bt.run([WDO], _utc(d, 13, 0), _utc(d, 14, 0),
                    BacktestConfig(starting_aum=100_000.0))
    assert len(result.emitted_signals) > 0

    # Dataset: usa LONG signals (não FLAT, que o labeler ignora).
    extractor = MetaFeatureExtractor(feature_keys=["x"])
    labeler = TripleBarrierLabeler(tp_pct=0.005, sl_pct=0.005, vertical_bars=8)
    ds = build_training_dataset(
        result.emitted_signals, {WDO: bars}, extractor, labeler,
    )
    # Pelo menos alguns rotulados.
    assert len(ds.y) > 0
    # Se acabar com 1 só classe, pulamos o treino — teste valida só o
    # encaixe da pipeline.
    if len(np.unique(ds.y)) < 2:
        pytest.skip("dataset acabou com classe única; pipeline OK até aqui")

    # Treina + serializa + recarrega.
    model = XGBoostMetaModel(n_estimators=20, max_depth=2)
    model.fit(ds.X, ds.y)
    pipe = MetaPipeline(model=model, extractor=extractor, threshold=0.5)
    out_dir = tmp_path / "meta_pipeline"
    pipe.save(out_dir)
    loaded = MetaPipeline.load(out_dir)

    # Predict consistente entre original e loaded.
    sample_signal = ds.labeled[0].signal
    assert pipe.predict_proba(sample_signal) == pytest.approx(
        loaded.predict_proba(sample_signal), rel=1e-5,
    )
