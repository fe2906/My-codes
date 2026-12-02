"""MockBloombergFeed: exigir start(), idempotência do subscribe, push → bus."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from data.ingestion.bus import MarketDataBus
from data.ingestion.feed import MockBloombergFeed
from data.ingestion.types import Bar, Tick, TickType


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def test_subscribe_requires_start():
    feed = MockBloombergFeed(MarketDataBus())
    with pytest.raises(RuntimeError):
        feed.subscribe(["WDOA Curncy"])


def test_subscribe_is_idempotent():
    feed = MockBloombergFeed(MarketDataBus())
    feed.start()
    feed.subscribe(["WDOA Curncy", "XBA Index"])
    feed.subscribe(["WDOA Curncy"])  # já assinado
    feed.subscribe(["XBA Index", "WDOA Curncy"])
    assert feed.active_tickers() == {"WDOA Curncy", "XBA Index"}


def test_push_unsubscribed_is_rejected():
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    feed.subscribe(["WDOA Curncy"])
    with pytest.raises(RuntimeError):
        feed.push_tick(Tick(ticker="XBA Index", ts=_ts("2026-05-01T13:30:00"),
                            tick_type=TickType.TRADE, price=130_000.0))


def test_push_tick_reaches_bus():
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    feed.subscribe(["WDOA Curncy"])
    feed.push_tick(Tick(ticker="WDOA Curncy", ts=_ts("2026-05-01T13:30:00"),
                        tick_type=TickType.TRADE, price=5_120.5))
    assert bus.latest_tick("WDOA Curncy").price == 5_120.5


def test_seeded_historical_filters_by_range():
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    bars = [
        Bar(ticker="WDOA Curncy",
            ts_open=_ts(f"2026-05-01T13:{m:02d}:00"),
            ts_close=_ts(f"2026-05-01T13:{m+1:02d}:00"),
            open=5_120.0 + m, high=5_121.0 + m, low=5_119.0 + m,
            close=5_120.5 + m, volume=100, num_events=10)
        for m in range(30, 40)
    ]
    feed.seed_historical("WDOA Curncy", bars)
    out = feed.historical_intraday_bars(
        "WDOA Curncy",
        start=_ts("2026-05-01T13:32:00"),
        end=_ts("2026-05-01T13:35:00"),
    )
    assert [b.ts_open.minute for b in out] == [32, 33, 34]
