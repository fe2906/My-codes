"""IntradayCache: persistência, dedupe por (ticker, ts, interval), filtro por range."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

duckdb = pytest.importorskip("duckdb")

from data.ingestion.cache import IntradayCache  # noqa: E402
from data.ingestion.types import Bar  # noqa: E402


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _bar(ticker: str, minute: int) -> Bar:
    return Bar(
        ticker=ticker,
        ts_open=_ts(f"2026-05-01T13:{minute:02d}:00"),
        ts_close=_ts(f"2026-05-01T13:{minute + 1:02d}:00"),
        open=5_120.0 + minute, high=5_121.0 + minute,
        low=5_119.0 + minute,  close=5_120.5 + minute,
        volume=100, num_events=10,
    )


@pytest.fixture
def cache(tmp_path):
    return IntradayCache(db_path=tmp_path / "intraday.duckdb")


def test_insert_and_recover(cache):
    bars = [_bar("WDOA Curncy", m) for m in range(30, 35)]
    inserted = cache.insert_bars(bars, interval_minutes=1)
    assert inserted == 5

    out = cache.get_bars(
        "WDOA Curncy",
        start=_ts("2026-05-01T13:30:00"),
        end=_ts("2026-05-01T13:35:00"),
        interval_minutes=1,
    )
    assert [b.ts_open.minute for b in out] == [30, 31, 32, 33, 34]


def test_insert_is_idempotent(cache):
    bars = [_bar("WDOA Curncy", m) for m in range(30, 33)]
    cache.insert_bars(bars, interval_minutes=1)
    again = cache.insert_bars(bars, interval_minutes=1)
    assert again == 0  # nada novo
    out = cache.get_bars("WDOA Curncy",
                        start=_ts("2026-05-01T13:00:00"),
                        end=_ts("2026-05-01T14:00:00"))
    assert len(out) == 3


def test_get_bars_filter_range(cache):
    bars = [_bar("WDOA Curncy", m) for m in range(30, 40)]
    cache.insert_bars(bars, interval_minutes=1)
    out = cache.get_bars(
        "WDOA Curncy",
        start=_ts("2026-05-01T13:33:00"),
        end=_ts("2026-05-01T13:36:00"),
    )
    assert [b.ts_open.minute for b in out] == [33, 34, 35]


def test_coverage_reports_first_and_last(cache):
    bars = [_bar("WDOA Curncy", m) for m in (30, 31, 39)]
    cache.insert_bars(bars, interval_minutes=1)
    cov = cache.coverage("WDOA Curncy")
    assert cov is not None
    first, last = cov
    assert first.minute == 30
    assert last.minute == 39


def test_coverage_none_when_empty(cache):
    assert cache.coverage("WDOA Curncy") is None


def test_tickers_listing(cache):
    cache.insert_bars([_bar("WDOA Curncy", 30)], interval_minutes=1)
    cache.insert_bars([_bar("XBA Index", 30)], interval_minutes=1)
    assert cache.tickers() == ["WDOA Curncy", "XBA Index"]
