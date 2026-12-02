"""Bus precisa: armazenar último estado, despachar callbacks (globais e por ticker)."""
from __future__ import annotations

from datetime import datetime, timezone

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, Tick, TickType, TopOfBook


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _tick(ticker: str, price: float) -> Tick:
    return Tick(ticker=ticker, ts=_ts("2026-05-01T13:30:00"),
                tick_type=TickType.TRADE, price=price, size=1)


def test_latest_tick_returns_most_recent():
    bus = MarketDataBus()
    bus.publish_tick(_tick("WDOA Curncy", 5_120.0))
    bus.publish_tick(_tick("WDOA Curncy", 5_121.5))
    assert bus.latest_tick("WDOA Curncy").price == 5_121.5
    assert bus.latest_tick("XBA Index") is None


def test_global_callback_receives_all_ticks():
    bus = MarketDataBus()
    received: list[Tick] = []
    bus.on_tick(received.append)  # global, sem ticker
    bus.publish_tick(_tick("WDOA Curncy", 5_120.0))
    bus.publish_tick(_tick("XBA Index", 130_500.0))
    assert [t.ticker for t in received] == ["WDOA Curncy", "XBA Index"]


def test_per_ticker_callback_filters():
    bus = MarketDataBus()
    only_wdo: list[Tick] = []
    bus.on_tick(only_wdo.append, ticker="WDOA Curncy")
    bus.publish_tick(_tick("WDOA Curncy", 5_120.0))
    bus.publish_tick(_tick("XBA Index", 130_500.0))
    assert len(only_wdo) == 1
    assert only_wdo[0].ticker == "WDOA Curncy"


def test_top_of_book_mid_and_spread():
    bus = MarketDataBus()
    bus.publish_top_of_book(TopOfBook(
        ticker="WDOA Curncy", ts=_ts("2026-05-01T13:30:00"),
        bid=5_120.0, bid_size=10, ask=5_120.5, ask_size=8,
    ))
    tob = bus.top_of_book("WDOA Curncy")
    assert tob.mid == 5_120.25
    assert tob.spread == 0.5


def test_known_tickers_aggregates_across_streams():
    bus = MarketDataBus()
    bus.publish_tick(_tick("WDOA Curncy", 5_120.0))
    bus.publish_top_of_book(TopOfBook(
        ticker="XBA Index", ts=_ts("2026-05-01T13:30:00"),
        bid=130_490.0, bid_size=5, ask=130_510.0, ask_size=5,
    ))
    assert bus.known_tickers() == {"WDOA Curncy", "XBA Index"}


def test_bar_published_and_recovered():
    bus = MarketDataBus()
    bar = Bar(
        ticker="WDOA Curncy",
        ts_open=_ts("2026-05-01T13:30:00"),
        ts_close=_ts("2026-05-01T13:31:00"),
        open=5_120.0, high=5_122.0, low=5_119.5, close=5_121.0,
        volume=2_345, num_events=312,
    )
    bus.publish_bar(bar)
    assert bus.latest_bar("WDOA Curncy") is bar
