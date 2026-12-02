"""TickHistoricalLoader: gap detection por dia + força refetch para hoje."""
from __future__ import annotations

from datetime import date, datetime, time, timezone

import pytest

duckdb = pytest.importorskip("duckdb")

from data.ingestion.bus import MarketDataBus  # noqa: E402
from data.ingestion.feed import MockBloombergFeed  # noqa: E402
from data.ingestion.tick_cache import IntradayTickCache  # noqa: E402
from data.ingestion.tick_historical import TickHistoricalLoader  # noqa: E402
from data.ingestion.types import Tick, TickType  # noqa: E402


def _utc(d: date, h: int = 13, m: int = 30) -> datetime:
    return datetime.combine(d, time(h, m), tzinfo=timezone.utc)


def _tick(ticker, d, h, m, s, price, size=1):
    ts = datetime.combine(d, time(h, m, s), tzinfo=timezone.utc)
    return Tick(ticker=ticker, ts=ts, tick_type=TickType.TRADE,
                price=price, size=size)


class CountingFeed(MockBloombergFeed):
    def __init__(self, bus):
        super().__init__(bus)
        self.history_calls: list[tuple[str, datetime, datetime]] = []

    def historical_intraday_ticks(self, ticker, start, end):
        self.history_calls.append((ticker, start, end))
        return super().historical_intraday_ticks(ticker, start, end)


@pytest.fixture
def cache(tmp_path):
    return IntradayTickCache(db_path=tmp_path / "ticks.duckdb")


@pytest.fixture
def feed():
    f = CountingFeed(MarketDataBus())
    f.start()
    return f


def test_first_load_calls_feed_per_day(cache, feed):
    feed.seed_historical_ticks("WDOA Curncy", [
        _tick("WDOA Curncy", date(2026, 4, 28), 13, 30, 0, 5_120.0),
        _tick("WDOA Curncy", date(2026, 4, 29), 13, 30, 0, 5_121.0),
        _tick("WDOA Curncy", date(2026, 4, 30), 13, 30, 0, 5_122.0),
    ])
    loader = TickHistoricalLoader(feed, cache,
                                  today_provider=lambda: date(2026, 5, 5))
    out = loader.load_range("WDOA Curncy",
                            _utc(date(2026, 4, 28)),
                            _utc(date(2026, 5, 1)))
    assert len(out) == 3
    assert len(feed.history_calls) == 4   # 28, 29, 30, 1-mai (vazio)


def test_second_load_hits_cache(cache, feed):
    feed.seed_historical_ticks("WDOA Curncy", [
        _tick("WDOA Curncy", date(2026, 4, 29), 13, 30, 0, 5_121.0),
    ])
    loader = TickHistoricalLoader(feed, cache,
                                  today_provider=lambda: date(2026, 5, 5))
    loader.load_range("WDOA Curncy",
                      _utc(date(2026, 4, 29)),
                      _utc(date(2026, 4, 30)))
    feed.history_calls.clear()
    out = loader.load_range("WDOA Curncy",
                            _utc(date(2026, 4, 29)),
                            _utc(date(2026, 4, 30)))
    assert len(out) == 1
    assert feed.history_calls == []


def test_today_always_refetched(cache, feed):
    today = date(2026, 5, 5)
    feed.seed_historical_ticks("WDOA Curncy", [
        _tick("WDOA Curncy", today, 13, 30, 0, 5_125.0),
    ])
    loader = TickHistoricalLoader(feed, cache, today_provider=lambda: today)
    loader.load_range("WDOA Curncy", _utc(today, 13, 0), _utc(today, 14, 0))
    feed.history_calls.clear()
    loader.load_range("WDOA Curncy", _utc(today, 13, 0), _utc(today, 14, 0))
    assert len(feed.history_calls) == 1


def test_empty_day_marked_so_no_refetch(cache, feed):
    loader = TickHistoricalLoader(feed, cache,
                                  today_provider=lambda: date(2026, 5, 5))
    loader.load_range("WDOA Curncy",
                      _utc(date(2026, 4, 29)),
                      _utc(date(2026, 4, 30)))
    feed.history_calls.clear()
    loader.load_range("WDOA Curncy",
                      _utc(date(2026, 4, 29)),
                      _utc(date(2026, 4, 30)))
    assert feed.history_calls == []


def test_missing_days_helper(cache, feed):
    today = date(2026, 5, 10)
    loader = TickHistoricalLoader(feed, cache, today_provider=lambda: today)
    loader.load_range("WDOA Curncy",
                      _utc(date(2026, 4, 28)),
                      _utc(date(2026, 4, 30)))
    missing = loader.missing_days(
        "WDOA Curncy",
        _utc(date(2026, 4, 28)),
        _utc(date(2026, 5, 1)),
    )
    assert missing == [date(2026, 5, 1)]


def test_naive_datetime_rejected(cache, feed):
    loader = TickHistoricalLoader(feed, cache,
                                  today_provider=lambda: date(2026, 5, 1))
    with pytest.raises(ValueError):
        loader.load_range("WDOA Curncy",
                          datetime(2026, 4, 28, 13, 0),  # tz-naive
                          _utc(date(2026, 4, 29)))


def test_partial_range_only_fetches_missing_days(cache, feed):
    feed.seed_historical_ticks("WDOA Curncy", [
        _tick("WDOA Curncy", date(2026, 4, 28), 13, 30, 0, 5_120.0),
        _tick("WDOA Curncy", date(2026, 4, 29), 13, 30, 0, 5_121.0),
        _tick("WDOA Curncy", date(2026, 4, 30), 13, 30, 0, 5_122.0),
    ])
    loader = TickHistoricalLoader(feed, cache,
                                  today_provider=lambda: date(2026, 5, 10))
    loader.load_range("WDOA Curncy",
                      _utc(date(2026, 4, 28)),
                      _utc(date(2026, 4, 30)))
    feed.history_calls.clear()
    loader.load_range("WDOA Curncy",
                      _utc(date(2026, 4, 28)),
                      _utc(date(2026, 5, 1)))
    fetched_days = {call[1].date() for call in feed.history_calls}
    assert fetched_days == {date(2026, 5, 1)}
