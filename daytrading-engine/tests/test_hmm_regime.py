"""HMMRegimeDetector: warmup, multi-ticker, detecção de regimes."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

hmmlearn = pytest.importorskip("hmmlearn")
np = pytest.importorskip("numpy")

from data.ingestion.types import Bar  # noqa: E402
from features.regime.hmm import HMMRegimeDetector  # noqa: E402


def _bar(ticker: str, close: float, t: int = 0) -> Bar:
    ts = datetime(2026, 5, 4, tzinfo=timezone.utc) + timedelta(seconds=t)
    return Bar(ticker=ticker, ts_open=ts, ts_close=ts,
               open=close, high=close, low=close, close=close,
               volume=10, num_events=1)


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        HMMRegimeDetector(n_states=1)
    with pytest.raises(ValueError):
        HMMRegimeDetector(vol_window=1)
    with pytest.raises(ValueError):
        HMMRegimeDetector(n_states=2, warmup_bars=5)  # < n_states*5


def test_no_state_during_warmup():
    det = HMMRegimeDetector(n_states=2, warmup_bars=50, retrain_every_bars=120)
    p = 100.0
    rng = random.Random(0)
    for i in range(40):
        p *= math.exp(rng.gauss(0, 0.001))
        assert det.update(_bar("X", p, i)) is None
    assert det.current_state("X") is None


def test_state_emitted_after_warmup():
    det = HMMRegimeDetector(n_states=2, warmup_bars=60, retrain_every_bars=200)
    p = 100.0
    rng = random.Random(1)
    last = None
    for i in range(120):
        p *= math.exp(rng.gauss(0, 0.001))
        last = det.update(_bar("X", p, i))
    assert last is not None
    assert last in (0, 1)


def test_state_probabilities_sum_to_one():
    det = HMMRegimeDetector(n_states=2, warmup_bars=60)
    p = 100.0
    rng = random.Random(2)
    for i in range(120):
        p *= math.exp(rng.gauss(0, 0.001))
        det.update(_bar("X", p, i))
    probs = det.state_probabilities("X")
    assert probs is not None
    assert len(probs) == 2
    assert abs(sum(probs) - 1.0) < 1e-6


def test_multi_ticker_isolation():
    det = HMMRegimeDetector(n_states=2, warmup_bars=60)
    rng = random.Random(3)
    pa, pb = 100.0, 200.0
    for i in range(80):
        pa *= math.exp(rng.gauss(0, 0.001))
        pb *= math.exp(rng.gauss(0, 0.005))
        det.update(_bar("A", pa, i * 2))
        det.update(_bar("B", pb, i * 2 + 1))
    sa = det.current_state("A")
    sb = det.current_state("B")
    assert sa in (0, 1)
    assert sb in (0, 1)
    # Models são independentes — check via state_means.
    means_a = det.state_means("A")
    means_b = det.state_means("B")
    assert means_a != means_b


def test_low_vol_and_high_vol_regime_distinguishable():
    """Série sintética: 80 bars vol baixa, 80 bars vol alta. HMM deve
    achar dois estados, e o último estado (vol alta) deve ter mean_vol
    maior que o outro."""
    det = HMMRegimeDetector(n_states=2, warmup_bars=80, retrain_every_bars=200)
    rng = random.Random(42)
    p = 100.0
    for i in range(80):
        p *= math.exp(rng.gauss(0, 0.0005))   # vol baixa
        det.update(_bar("X", p, i))
    for i in range(80):
        p *= math.exp(rng.gauss(0, 0.005))    # vol 10x maior
        det.update(_bar("X", p, 80 + i))
    state = det.current_state("X")
    means = det.state_means("X")
    assert state is not None and means is not None
    high_state = max(range(2), key=lambda k: means[k][1])
    assert state == high_state, (
        f"último regime deveria ser o de alta vol; estado={state} means={means}"
    )


def test_low_vol_state_helper():
    det = HMMRegimeDetector(n_states=2, warmup_bars=80, retrain_every_bars=200)
    rng = random.Random(5)
    p = 100.0
    for i in range(80):
        p *= math.exp(rng.gauss(0, 0.0005))
        det.update(_bar("X", p, i))
    for i in range(80):
        p *= math.exp(rng.gauss(0, 0.005))
        det.update(_bar("X", p, 80 + i))
    low = det.low_vol_state("X")
    means = det.state_means("X")
    assert low is not None and means is not None
    # low_vol_state deve corresponder ao estado de menor mean_vol.
    assert low == min(range(2), key=lambda k: means[k][1])


def test_reset_clears_state():
    det = HMMRegimeDetector(n_states=2, warmup_bars=60)
    rng = random.Random(7)
    p = 100.0
    for i in range(80):
        p *= math.exp(rng.gauss(0, 0.001))
        det.update(_bar("X", p, i))
    assert det.current_state("X") is not None
    det.reset("X")
    assert det.current_state("X") is None
    assert det.state_means("X") is None


def test_reset_global():
    det = HMMRegimeDetector(n_states=2, warmup_bars=60)
    rng = random.Random(9)
    pa, pb = 100.0, 200.0
    for i in range(80):
        pa *= math.exp(rng.gauss(0, 0.001))
        pb *= math.exp(rng.gauss(0, 0.001))
        det.update(_bar("A", pa, i * 2))
        det.update(_bar("B", pb, i * 2 + 1))
    det.reset()
    assert det.current_state("A") is None
    assert det.current_state("B") is None


# ---------- helper ----------
import math  # noqa: E402  (usado em todos os testes via _bar/log)
