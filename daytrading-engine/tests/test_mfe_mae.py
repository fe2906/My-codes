"""compute_mfe_mae: cálculo de máximas excursões a favor/contra durante o trade."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from analytics.trade import Trade, compute_mfe_mae
from data.ingestion.types import Bar


T = "WDOA Curncy"


def _ts(t: int) -> datetime:
    return datetime(2026, 5, 4, 13, 0, tzinfo=timezone.utc) + timedelta(seconds=t)


def _bar(close: float, t: int, *, high: float | None = None,
         low: float | None = None) -> Bar:
    return Bar(ticker=T, ts_open=_ts(t), ts_close=_ts(t),
               open=close, high=high if high else close,
               low=low if low else close, close=close,
               volume=10, num_events=1)


def _trade(side: str, entry: float, exit: float,
           entry_t: int = 0, exit_t: int = 300) -> Trade:
    return Trade(ticker=T, side=side, quantity=1,
                 entry_price=entry, exit_price=exit,
                 entry_ts=_ts(entry_t), exit_ts=_ts(exit_t),
                 pnl=0.0, fees=0.0, strategy_id="x",
                 holding_seconds=exit_t - entry_t)


def test_long_mfe_high_wins():
    """LONG: bar com high=110 entre entry e exit. MFE = (110-100) × pv × qty."""
    bars = [
        _bar(100.0, t=0),
        _bar(105.0, t=60, high=110.0),    # high máximo
        _bar(102.0, t=120),
    ]
    trade = _trade("long", 100.0, 102.0)
    mfe, mae = compute_mfe_mae(trade, bars, point_value=10.0)
    assert mfe == pytest.approx(100.0)   # 10 pts × 10
    # Mae: low menor = 100 (do bar 0), 105 (low default = 105), 102. min = 100.
    # mae_pts = 100 - 100 = 0.
    assert mae == pytest.approx(0.0)


def test_long_mae_low_loses():
    """LONG: bar com low=95 → MAE negativo."""
    bars = [
        _bar(100.0, t=0),
        _bar(102.0, t=60, low=95.0),
        _bar(101.0, t=120),
    ]
    trade = _trade("long", 100.0, 101.0)
    mfe, mae = compute_mfe_mae(trade, bars, point_value=10.0)
    assert mae == pytest.approx(-50.0)   # -5 pts × 10


def test_short_inverted():
    """SHORT: ganhos quando preço cai."""
    bars = [
        _bar(100.0, t=0),
        _bar(95.0, t=60, low=92.0),       # low favorece SHORT
        _bar(98.0, t=120, high=103.0),    # high vai contra
    ]
    trade = _trade("short", 100.0, 98.0)
    mfe, mae = compute_mfe_mae(trade, bars, point_value=10.0)
    # mfe SHORT: max(entry - low) = 100 - 92 = 8 → 80
    assert mfe == pytest.approx(80.0)
    # mae SHORT: min(entry - high) = 100 - 103 = -3 → -30
    assert mae == pytest.approx(-30.0)


def test_quantity_scales_mfe_mae():
    bars = [_bar(100.0, t=0), _bar(110.0, t=60)]
    trade = Trade(ticker=T, side="long", quantity=5,
                  entry_price=100.0, exit_price=110.0,
                  entry_ts=_ts(0), exit_ts=_ts(60),
                  pnl=0.0, fees=0.0, strategy_id="x",
                  holding_seconds=60.0)
    mfe, _ = compute_mfe_mae(trade, bars, point_value=10.0)
    assert mfe == pytest.approx(500.0)   # 10 pts × 10 × 5


def test_no_bars_in_window_returns_zero():
    bars = [_bar(100.0, t=10_000)]   # bar fora da janela
    trade = _trade("long", 100.0, 105.0, entry_t=0, exit_t=60)
    mfe, mae = compute_mfe_mae(trade, bars, point_value=10.0)
    assert mfe == 0.0 and mae == 0.0


def test_other_ticker_filtered_out():
    other_bar = Bar(ticker="OTHER", ts_open=_ts(60), ts_close=_ts(60),
                    open=100.0, high=200.0, low=50.0, close=100.0,
                    volume=10, num_events=1)
    bars = [_bar(100.0, t=0), other_bar, _bar(101.0, t=120)]
    trade = _trade("long", 100.0, 101.0)
    mfe, mae = compute_mfe_mae(trade, bars, point_value=10.0)
    # OTHER ignorado; só bars de T = entry@100 + exit@101 sem high/low extra.
    assert mfe == pytest.approx(10.0)    # 1 pt × 10
    assert mae == pytest.approx(0.0)
