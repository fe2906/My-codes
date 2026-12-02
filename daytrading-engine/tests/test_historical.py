"""HistoricalLoader: gap detection por dia + força refetch para hoje."""
from __future__ import annotations

from datetime import date, datetime, time, timezone

import pytest

duckdb = pytest.importorskip("duckdb")

from data.ingestion.cache import IntradayCache  # noqa: E402
from data.ingestion.feed import MockBloombergFeed  # noqa: E402
from data.ingestion.bus import MarketDataBus  # noqa: E402
from data.ingestion.historical import HistoricalLoader  # noqa: E402
from data.ingestion.types import Bar  # noqa: E402


def _utc(d: date, h: int = 13, m: int = 30) -> datetime:
    return datetime.combine(d, time(h, m), tzinfo=timezone.utc)


def _bar(ticker: str, d: date, minute: int) -> Bar:
    ts = datetime.combine(d, time(13, minute), tzinfo=timezone.utc)
    return Bar(
        ticker=ticker, ts_open=ts, ts_close=ts,
        open=100.0 + minute, high=101.0 + minute,
        low=99.0 + minute,   close=100.5 + minute,
        volume=10, num_events=1,
    )


class CountingFeed(MockBloombergFeed):
    def __init__(self, bus: MarketDataBus) -> None:
        super().__init__(bus)
        self.history_calls: list[tuple[str, datetime, datetime]] = []

    def historical_intraday_bars(self, ticker, start, end, interval_minutes=1):
        self.history_calls.append((ticker, start, end))
        return super().historical_intraday_bars(ticker, start, end, interval_minutes)


@pytest.fixture
def cache(tmp_path):
    return IntradayCache(db_path=tmp_path / "intraday.duckdb")


@pytest.fixture
def feed():
    bus = MarketDataBus()
    f = CountingFeed(bus)
    f.start()
    return f


def test_first_load_calls_feed_for_each_day(cache, feed):
    feed.seed_historical("WDOA Curncy", [
        _bar("WDOA Curncy", date(2026, 4, 28), 30),
        _bar("WDOA Curncy", date(2026, 4, 29), 30),
        _bar("WDOA Curncy", date(2026, 4, 30), 30),
    ])
    loader = HistoricalLoader(feed, cache, today_provider=lambda: date(2026, 5, 5))
    bars = loader.load_range(
        "WDOA Curncy",
        start=_utc(date(2026, 4, 28)),
        end=_utc(date(2026, 5, 1)),
    )
    assert len(bars) == 3
    assert len(feed.history_calls) == 4  # 28, 29, 30, 01-mai (vazio)


def test_second_load_hits_cache_zero_feed_calls(cache, feed):
    feed.seed_historical("WDOA Curncy", [_bar("WDOA Curncy", date(2026, 4, 29), 30)])
    loader = HistoricalLoader(feed, cache, today_provider=lambda: date(2026, 5, 5))

    loader.load_range("WDOA Curncy", _utc(date(2026, 4, 29)), _utc(date(2026, 4, 30)))
    feed.history_calls.clear()

    bars = loader.load_range(
        "WDOA Curncy",
        _utc(date(2026, 4, 29)),
        _utc(date(2026, 4, 30)),
    )
    assert len(bars) == 1
    assert feed.history_calls == []  # cache absorveu


def test_empty_day_marked_so_we_dont_refetch(cache, feed):
    # Seed nada — feed retorna vazio para 2026-04-29 (feriado).
    loader = HistoricalLoader(feed, cache, today_provider=lambda: date(2026, 5, 5))
    loader.load_range("WDOA Curncy", _utc(date(2026, 4, 29)), _utc(date(2026, 4, 30)))
    feed.history_calls.clear()
    loader.load_range("WDOA Curncy", _utc(date(2026, 4, 29)), _utc(date(2026, 4, 30)))
    assert feed.history_calls == [], "dia vazio já consultado não deve gastar quota"


def test_today_always_refetched(cache, feed):
    today = date(2026, 5, 5)
    feed.seed_historical("WDOA Curncy", [_bar("WDOA Curncy", today, 30)])
    loader = HistoricalLoader(feed, cache, today_provider=lambda: today)

    loader.load_range("WDOA Curncy", _utc(today, 13, 0), _utc(today, 14, 0))
    feed.history_calls.clear()
    loader.load_range("WDOA Curncy", _utc(today, 13, 0), _utc(today, 14, 0))
    assert len(feed.history_calls) == 1, "hoje precisa re-fetchar (pregão em curso)"


def test_partial_range_only_fetches_missing_days(cache, feed):
    feed.seed_historical("WDOA Curncy", [
        _bar("WDOA Curncy", date(2026, 4, 28), 30),
        _bar("WDOA Curncy", date(2026, 4, 29), 30),
        _bar("WDOA Curncy", date(2026, 4, 30), 30),
    ])
    loader = HistoricalLoader(feed, cache, today_provider=lambda: date(2026, 5, 10))

    # Primeiro load só os 2 primeiros dias.
    loader.load_range("WDOA Curncy", _utc(date(2026, 4, 28)), _utc(date(2026, 4, 30)))
    feed.history_calls.clear()

    # Segundo load estende até 01/05 — só o último dia deve ir ao feed.
    loader.load_range("WDOA Curncy", _utc(date(2026, 4, 28)), _utc(date(2026, 5, 1)))
    fetched_days = {call[1].date() for call in feed.history_calls}
    assert fetched_days == {date(2026, 5, 1)}


def test_missing_days_helper(cache, feed):
    today = date(2026, 5, 10)
    loader = HistoricalLoader(feed, cache, today_provider=lambda: today)
    loader.load_range("WDOA Curncy", _utc(date(2026, 4, 28)), _utc(date(2026, 4, 30)))

    missing = loader.missing_days(
        "WDOA Curncy",
        _utc(date(2026, 4, 28)),
        _utc(date(2026, 5, 1)),
    )
    assert missing == [date(2026, 5, 1)]


def test_naive_datetime_rejected(cache, feed):
    loader = HistoricalLoader(feed, cache, today_provider=lambda: date(2026, 5, 1))
    with pytest.raises(ValueError):
        loader.load_range(
            "WDOA Curncy",
            datetime(2026, 4, 28, 13, 0),  # tz-naive
            _utc(date(2026, 4, 29)),
        )
