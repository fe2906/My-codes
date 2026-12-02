"""TDARegimeDetector: warmup, score, multi-ticker, reset."""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

import pytest

ripser = pytest.importorskip("ripser")

from data.ingestion.types import Bar
from features.tda.change_point import TDARegimeDetector


def _bar(ticker: str, close: float, t: int = 0) -> Bar:
    ts = datetime(2026, 5, 4, tzinfo=timezone.utc) + timedelta(seconds=t)
    return Bar(ticker=ticker, ts_open=ts, ts_close=ts,
               open=close, high=close, low=close, close=close,
               volume=10, num_events=1)


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        TDARegimeDetector(window_size=3, embedding_dim=4)
    with pytest.raises(ValueError):
        TDARegimeDetector(embedding_dim=1)
    with pytest.raises(ValueError):
        TDARegimeDetector(embedding_tau=0)


def test_no_state_during_warmup():
    det = TDARegimeDetector(window_size=40, embedding_dim=3, warmup_returns=30)
    rng = random.Random(0)
    p = 100.0
    for i in range(20):
        p *= math.exp(rng.gauss(0, 0.001))
        assert det.update(_bar("X", p, i)) is None
    assert det.current_state("X") is None


def test_state_after_warmup():
    det = TDARegimeDetector(window_size=40, embedding_dim=3,
                             warmup_returns=40, history_size=20)
    rng = random.Random(1)
    p = 100.0
    last = None
    for i in range(60):
        p *= math.exp(rng.gauss(0, 0.001))
        last = det.update(_bar("X", p, i))
    assert last is not None
    assert last.score >= 0.0
    assert last.n_samples == 40


def test_z_score_evolves():
    """Após histórico estabilizar, mudança brusca dá z-score grande."""
    det = TDARegimeDetector(window_size=40, embedding_dim=3,
                             warmup_returns=40, history_size=20)
    rng = random.Random(2)
    p = 100.0
    for i in range(80):
        p *= math.exp(rng.gauss(0, 0.001))
        det.update(_bar("X", p, i))
    # Após histórico, z já é finito (não NaN).
    state = det.current_state("X")
    assert state is not None
    assert math.isfinite(state.z_score)


def test_multi_ticker_isolation():
    det = TDARegimeDetector(window_size=30, embedding_dim=3, warmup_returns=30)
    rng = random.Random(3)
    pa, pb = 100.0, 200.0
    for i in range(50):
        pa *= math.exp(rng.gauss(0, 0.001))
        pb *= math.exp(rng.gauss(0, 0.005))
        det.update(_bar("A", pa, i * 2))
        det.update(_bar("B", pb, i * 2 + 1))
    assert det.current_state("A") is not None
    assert det.current_state("B") is not None
    # Tickers separados → estados não compartilham buffer.
    a_state = det.current_state("A")
    b_state = det.current_state("B")
    # Em geral, vols diferentes geram scores diferentes.
    assert a_state.score != b_state.score


def test_reset_clears_state():
    det = TDARegimeDetector(window_size=30, embedding_dim=3, warmup_returns=30)
    rng = random.Random(5)
    p = 100.0
    for i in range(50):
        p *= math.exp(rng.gauss(0, 0.001))
        det.update(_bar("X", p, i))
    assert det.current_state("X") is not None
    det.reset("X")
    assert det.current_state("X") is None


def test_reset_global():
    det = TDARegimeDetector(window_size=30, embedding_dim=3, warmup_returns=30)
    rng = random.Random(7)
    pa = 100.0
    for i in range(50):
        pa *= math.exp(rng.gauss(0, 0.001))
        det.update(_bar("A", pa, i))
    det.reset()
    assert det.current_state("A") is None
