"""IntradayTickCache: persistência DuckDB, dedup, filtro por range/tipo, ledger."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

duckdb = pytest.importorskip("duckdb")

from data.ingestion.tick_cache import IntradayTickCache  # noqa: E402
from data.ingestion.types import Tick, TickType  # noqa: E402


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _tick(ticker, ts, price, size, ttype=TickType.TRADE):
    return Tick(ticker=ticker, ts=ts, tick_type=ttype, price=price, size=size)


@pytest.fixture
def cache(tmp_path):
    return IntradayTickCache(db_path=tmp_path / "ticks.duckdb")


def test_insert_and_recover(cache):
    ticks = [
        _tick("WDOA Curncy", _ts(f"2026-05-04T13:30:0{i}"), 5_120.0 + i, 1)
        for i in range(5)
    ]
    n = cache.insert_ticks(ticks)
    assert n == 5
    out = cache.get_ticks("WDOA Curncy",
                          _ts("2026-05-04T13:00:00"),
                          _ts("2026-05-04T14:00:00"))
    assert len(out) == 5
    assert [t.price for t in out] == [5_120.0, 5_121.0, 5_122.0, 5_123.0, 5_124.0]


def test_insert_is_idempotent(cache):
    ticks = [
        _tick("WDOA Curncy", _ts(f"2026-05-04T13:30:0{i}"), 5_120.0 + i, 1)
        for i in range(3)
    ]
    cache.insert_ticks(ticks)
    again = cache.insert_ticks(ticks)
    assert again == 0


def test_filter_by_range(cache):
    ticks = [
        _tick("WDOA Curncy", _ts(f"2026-05-04T13:3{m}:00"), 5_120.0, 1)
        for m in range(0, 10)
    ]
    cache.insert_ticks(ticks)
    out = cache.get_ticks("WDOA Curncy",
                          _ts("2026-05-04T13:33:00"),
                          _ts("2026-05-04T13:36:00"))
    assert len(out) == 3
    assert [t.ts.minute for t in out] == [33, 34, 35]


def test_filter_by_type(cache):
    cache.insert_ticks([
        _tick("X", _ts("2026-05-04T13:30:00"), 100.0, 1, TickType.TRADE),
        _tick("X", _ts("2026-05-04T13:30:01"), 100.0, 1, TickType.BID),
        _tick("X", _ts("2026-05-04T13:30:02"), 100.5, 1, TickType.ASK),
    ])
    out = cache.get_ticks("X",
                          _ts("2026-05-04T13:00:00"),
                          _ts("2026-05-04T14:00:00"),
                          tick_types=[TickType.TRADE])
    assert len(out) == 1
    assert out[0].tick_type is TickType.TRADE


def test_multi_ticker_isolation(cache):
    cache.insert_ticks([
        _tick("WDOA Curncy", _ts("2026-05-04T13:30:00"), 5_120.0, 1),
        _tick("XBA Index", _ts("2026-05-04T13:30:00"), 130_000.0, 5),
    ])
    wdo = cache.get_ticks("WDOA Curncy", _ts("2026-05-04T13:00:00"),
                          _ts("2026-05-04T14:00:00"))
    win = cache.get_ticks("XBA Index", _ts("2026-05-04T13:00:00"),
                          _ts("2026-05-04T14:00:00"))
    assert len(wdo) == 1 and wdo[0].price == 5_120.0
    assert len(win) == 1 and win[0].price == 130_000.0


def test_coverage_reports_first_and_last(cache):
    cache.insert_ticks([
        _tick("X", _ts("2026-05-04T13:30:00"), 100.0, 1),
        _tick("X", _ts("2026-05-04T13:35:00"), 101.0, 1),
        _tick("X", _ts("2026-05-04T13:40:00"), 102.0, 1),
    ])
    cov = cache.coverage("X")
    assert cov is not None
    first, last = cov
    assert first == _ts("2026-05-04T13:30:00")
    assert last == _ts("2026-05-04T13:40:00")


def test_coverage_none_when_empty(cache):
    assert cache.coverage("X") is None


def test_mark_and_query_fetched_dates(cache):
    cache.mark_fetched("WDOA Curncy", date(2026, 4, 28), tick_count=1234)
    cache.mark_fetched("WDOA Curncy", date(2026, 4, 29), tick_count=987)
    fetched = cache.fetched_dates("WDOA Curncy",
                                  date(2026, 4, 25), date(2026, 5, 1))
    assert fetched == {date(2026, 4, 28), date(2026, 4, 29)}


def test_mark_replaces_count(cache):
    cache.mark_fetched("X", date(2026, 4, 28), tick_count=100)
    cache.mark_fetched("X", date(2026, 4, 28), tick_count=200)
    # Apenas verificamos que não há duplicação — semântica REPLACE.
    fetched = cache.fetched_dates("X", date(2026, 4, 28), date(2026, 4, 28))
    assert fetched == {date(2026, 4, 28)}


def test_persistence_across_instances(tmp_path):
    p = tmp_path / "ticks.duckdb"
    c1 = IntradayTickCache(db_path=p)
    c1.insert_ticks([_tick("X", _ts("2026-05-04T13:30:00"), 100.0, 1)])
    c2 = IntradayTickCache(db_path=p)
    out = c2.get_ticks("X", _ts("2026-05-04T13:00:00"),
                       _ts("2026-05-04T14:00:00"))
    assert len(out) == 1
