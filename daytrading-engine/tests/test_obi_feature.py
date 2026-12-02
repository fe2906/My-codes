"""OrderBookImbalance: range, EMA, multi-ticker isolation."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from data.ingestion.types import TopOfBook
from features.microstructure import OrderBookImbalance


def _tob(ticker: str, bid: float, bid_size: int, ask: float, ask_size: int) -> TopOfBook:
    return TopOfBook(
        ticker=ticker, ts=datetime(2026, 5, 4, tzinfo=timezone.utc),
        bid=bid, bid_size=bid_size, ask=ask, ask_size=ask_size,
    )


def test_balanced_book_yields_zero():
    f = OrderBookImbalance()
    assert f.update(_tob("WDOA Curncy", 5120.0, 10, 5120.5, 10)) == 0.0


def test_buy_pressure_positive():
    f = OrderBookImbalance()
    assert f.update(_tob("WDOA Curncy", 5120.0, 30, 5120.5, 10)) == pytest.approx(0.5)


def test_sell_pressure_negative():
    f = OrderBookImbalance()
    assert f.update(_tob("WDOA Curncy", 5120.0, 5, 5120.5, 15)) == pytest.approx(-0.5)


def test_extreme_one_side_clips_to_one():
    f = OrderBookImbalance()
    assert f.update(_tob("WDOA Curncy", 5120.0, 100, 5120.5, 0)) == 1.0
    assert f.update(_tob("WDOA Curncy", 5120.0, 0, 5120.5, 50)) == -1.0


def test_zero_total_returns_none():
    f = OrderBookImbalance()
    assert f.update(_tob("WDOA Curncy", 5120.0, 0, 5120.5, 0)) is None


def test_missing_sizes_returns_none():
    f = OrderBookImbalance()
    tob = TopOfBook(ticker="X", ts=datetime(2026, 5, 4, tzinfo=timezone.utc),
                    bid=1.0, bid_size=None, ask=2.0, ask_size=10)
    assert f.update(tob) is None


def test_ema_smooths():
    f = OrderBookImbalance(ema_alpha=0.5)
    a = f.update(_tob("WDOA Curncy", 0, 100, 0, 0))   # OBI = +1
    b = f.update(_tob("WDOA Curncy", 0, 0, 0, 100))   # OBI = -1, EMA = 0.5*(-1)+0.5*1 = 0
    assert a == 1.0
    assert b == pytest.approx(0.0)


def test_ema_invalid_alpha_rejected():
    with pytest.raises(ValueError):
        OrderBookImbalance(ema_alpha=0)
    with pytest.raises(ValueError):
        OrderBookImbalance(ema_alpha=1.5)


def test_multi_ticker_isolation():
    f = OrderBookImbalance()
    f.update(_tob("WDOA Curncy", 0, 30, 0, 10))   # +0.5
    f.update(_tob("XBA Index", 0, 5, 0, 15))      # -0.5
    assert f.value("WDOA Curncy") == pytest.approx(0.5)
    assert f.value("XBA Index") == pytest.approx(-0.5)


def test_reset_clears_state():
    f = OrderBookImbalance()
    f.update(_tob("WDOA Curncy", 0, 30, 0, 10))
    f.reset("WDOA Curncy")
    assert f.value("WDOA Curncy") is None


def test_value_before_update_is_none():
    f = OrderBookImbalance()
    assert f.value("WDOA Curncy") is None
