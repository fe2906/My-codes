"""TripleBarrierLabeler: TP/SL/vertical, LONG e SHORT, tie handling, edge cases."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from data.ingestion.types import Bar
from meta.triple_barrier import BarrierHit, TripleBarrierLabeler
from strategies.base import Signal, SignalType


T = "WDOA Curncy"


def _ts(t: int = 0) -> datetime:
    return datetime(2026, 5, 4, 13, 30, tzinfo=timezone.utc) + timedelta(seconds=t)


def _bar(close: float, *, t: int = 0, high: float | None = None,
         low: float | None = None) -> Bar:
    h = close if high is None else high
    l = close if low is None else low
    return Bar(ticker=T, ts_open=_ts(t), ts_close=_ts(t),
               open=close, high=h, low=l, close=close,
               volume=10, num_events=1)


def _signal(side: SignalType, t: int = 0) -> Signal:
    return Signal(strategy_id="x", timestamp=_ts(t),
                  target_ticker=T, signal=side)


# ---------- LONG ----------

def test_long_tp_first():
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=10)
    # entry @ 100; TP = 101, SL = 99
    bars = [
        _bar(100.0, t=0),         # entry
        _bar(100.5, t=60),        # nada
        _bar(101.5, high=101.5, low=100.0, t=120),    # TP atingido
    ]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {T: bars})
    assert len(out) == 1
    lab = out[0]
    assert lab.label == 1
    assert lab.barrier_hit is BarrierHit.TP
    assert lab.exit_price == pytest.approx(101.0)
    assert lab.holding_bars == 2
    assert lab.pnl_pct == pytest.approx(0.01)


def test_long_sl_first():
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=10)
    bars = [
        _bar(100.0, t=0),
        _bar(99.5, low=98.5, t=60),       # SL atingido (low <= 99)
        _bar(101.0, t=120),                # nunca usado
    ]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {T: bars})
    assert out[0].label == -1
    assert out[0].barrier_hit is BarrierHit.SL
    assert out[0].exit_price == pytest.approx(99.0)
    assert out[0].pnl_pct == pytest.approx(-0.01)


def test_long_vertical_timeout():
    labeler = TripleBarrierLabeler(tp_pct=0.05, sl_pct=0.05, vertical_bars=3)
    bars = [
        _bar(100.0, t=0),
        _bar(100.5, t=60),
        _bar(101.0, t=120),
        _bar(100.7, t=180),     # último bar do timeout
        _bar(150.0, t=240),     # ignorado (fora do horizonte)
    ]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {T: bars})
    assert out[0].label == 0
    assert out[0].barrier_hit is BarrierHit.VERTICAL
    assert out[0].exit_price == 100.7
    assert out[0].holding_bars == 3


# ---------- SHORT ----------

def test_short_tp_first():
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=10)
    # SHORT entry @ 100; TP = 99 (preço cai), SL = 101
    bars = [
        _bar(100.0, t=0),
        _bar(99.5, low=99.0, t=60),    # low atinge TP (= 99)
    ]
    out = labeler.label([_signal(SignalType.SHORT, t=0)], {T: bars})
    assert out[0].label == 1
    assert out[0].barrier_hit is BarrierHit.TP
    assert out[0].pnl_pct == pytest.approx(0.01)


def test_short_sl_first():
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=10)
    bars = [
        _bar(100.0, t=0),
        _bar(101.0, high=101.5, t=60),     # high acima de SL (101)
    ]
    out = labeler.label([_signal(SignalType.SHORT, t=0)], {T: bars})
    assert out[0].label == -1
    assert out[0].barrier_hit is BarrierHit.SL
    assert out[0].pnl_pct == pytest.approx(-0.01)


# ---------- Tie handling ----------

def test_tie_defaults_to_sl_first():
    """No mesmo bar, high>=TP E low<=SL — default = SL primeiro (worst case)."""
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=10)
    bars = [
        _bar(100.0, t=0),
        # high=102, low=98 — toca ambas TP (101) e SL (99) no mesmo bar
        _bar(100.0, high=102.0, low=98.0, t=60),
    ]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {T: bars})
    assert out[0].label == -1
    assert out[0].barrier_hit is BarrierHit.SL


def test_tie_can_resolve_tp_first():
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01,
                                   vertical_bars=10, sl_first_on_tie=False)
    bars = [
        _bar(100.0, t=0),
        _bar(100.0, high=102.0, low=98.0, t=60),
    ]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {T: bars})
    assert out[0].label == 1
    assert out[0].barrier_hit is BarrierHit.TP


# ---------- Skip / edge cases ----------

def test_flat_signals_skipped():
    labeler = TripleBarrierLabeler()
    bars = [_bar(100.0, t=0), _bar(101.0, t=60)]
    out = labeler.label([_signal(SignalType.FLAT, t=0)], {T: bars})
    assert out == []


def test_no_subsequent_bars_skipped():
    """Se não há bars após o entry, signal não pode ser rotulado."""
    labeler = TripleBarrierLabeler()
    bars = [_bar(100.0, t=0)]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {T: bars})
    assert out == []


def test_unknown_ticker_skipped():
    labeler = TripleBarrierLabeler()
    bars = [_bar(100.0, t=0), _bar(101.0, t=60)]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {"OTHER": bars})
    assert out == []


def test_signal_after_all_bars_skipped():
    labeler = TripleBarrierLabeler()
    bars = [_bar(100.0, t=0), _bar(101.0, t=60)]
    sig = _signal(SignalType.LONG, t=10_000)  # depois de todos os bars
    out = labeler.label([sig], {T: bars})
    assert out == []


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        TripleBarrierLabeler(tp_pct=0)
    with pytest.raises(ValueError):
        TripleBarrierLabeler(sl_pct=-0.01)
    with pytest.raises(ValueError):
        TripleBarrierLabeler(vertical_bars=0)


def test_multiple_signals():
    """Múltiplos signals no mesmo backtest — cada um rotulado separadamente."""
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=5)
    bars = [
        _bar(100.0, t=0),
        _bar(101.5, high=101.5, low=99.5, t=60),    # LONG @ t=0 → TP
        _bar(100.5, t=120),
        _bar(98.0, high=100.0, low=98.0, t=180),    # LONG @ t=120 → SL
    ]
    sig1 = _signal(SignalType.LONG, t=0)
    sig2 = _signal(SignalType.LONG, t=120)
    out = labeler.label([sig1, sig2], {T: bars})
    assert len(out) == 2
    assert out[0].label == 1
    assert out[1].label == -1


def test_asymmetric_tp_sl():
    """TP 2%, SL 1% — barreiras assimétricas funcionam."""
    labeler = TripleBarrierLabeler(tp_pct=0.02, sl_pct=0.01, vertical_bars=10)
    bars = [
        _bar(100.0, t=0),    # TP=102, SL=99
        _bar(101.5, t=60),   # nem TP nem SL
        _bar(102.5, high=102.5, low=101.0, t=120),   # TP atingido
    ]
    out = labeler.label([_signal(SignalType.LONG, t=0)], {T: bars})
    assert out[0].label == 1
    assert out[0].exit_price == pytest.approx(102.0)
    assert out[0].pnl_pct == pytest.approx(0.02)
