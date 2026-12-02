"""BarAggregator: ticks → bars sintéticos com alinhamento por bucket UTC."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from data.ingestion.aggregator import BarAggregator
from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, Tick, TickType


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _tick(ticker: str, price: float, size: int, ts: datetime) -> Tick:
    return Tick(ticker=ticker, ts=ts, tick_type=TickType.TRADE,
                price=price, size=size)


def test_invalid_interval_rejected():
    with pytest.raises(ValueError):
        BarAggregator(MarketDataBus(), interval_seconds=0)


def test_first_tick_does_not_emit_bar():
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    BarAggregator(bus, interval_seconds=60)

    bus.publish_tick(_tick("X", 100.0, 5, _ts("2026-05-04T13:30:15")))
    assert bars == []


def test_bar_emitted_when_bucket_changes():
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    BarAggregator(bus, interval_seconds=60)

    # 3 ticks no minuto 30
    bus.publish_tick(_tick("X", 100.0, 5, _ts("2026-05-04T13:30:00")))
    bus.publish_tick(_tick("X", 102.0, 3, _ts("2026-05-04T13:30:20")))
    bus.publish_tick(_tick("X", 99.0, 2, _ts("2026-05-04T13:30:40")))
    assert bars == []

    # tick que vira bucket fecha o bar do minuto 30
    bus.publish_tick(_tick("X", 101.0, 1, _ts("2026-05-04T13:31:05")))
    assert len(bars) == 1
    b = bars[0]
    assert b.ticker == "X"
    assert b.ts_open == _ts("2026-05-04T13:30:00")
    assert b.ts_close == _ts("2026-05-04T13:31:00")
    assert b.open == 100.0
    assert b.high == 102.0
    assert b.low == 99.0
    assert b.close == 99.0
    assert b.volume == 5 + 3 + 2
    assert b.num_events == 3


def test_bucket_alignment_to_utc_minute():
    """Bucket começa no início do minuto UTC, não na hora do primeiro tick."""
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    BarAggregator(bus, interval_seconds=60)

    bus.publish_tick(_tick("X", 100.0, 1, _ts("2026-05-04T13:30:42")))
    bus.publish_tick(_tick("X", 100.0, 1, _ts("2026-05-04T13:31:01")))

    assert len(bars) == 1
    assert bars[0].ts_open == _ts("2026-05-04T13:30:00")


def test_flush_emits_open_buckets():
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    agg = BarAggregator(bus, interval_seconds=60)

    bus.publish_tick(_tick("X", 100.0, 5, _ts("2026-05-04T13:30:15")))
    assert bars == []
    agg.flush()
    assert len(bars) == 1
    assert bars[0].volume == 5


def test_flush_clears_state_so_no_double_emit():
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    agg = BarAggregator(bus, interval_seconds=60)

    bus.publish_tick(_tick("X", 100.0, 5, _ts("2026-05-04T13:30:15")))
    agg.flush()
    agg.flush()  # idempotente
    assert len(bars) == 1


def test_multi_ticker_buckets_isolated():
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    BarAggregator(bus, interval_seconds=60)

    bus.publish_tick(_tick("WDOA Curncy", 5_120.0, 10, _ts("2026-05-04T13:30:00")))
    bus.publish_tick(_tick("XBA Index", 130_000.0, 5, _ts("2026-05-04T13:30:30")))
    bus.publish_tick(_tick("WDOA Curncy", 5_125.0, 8, _ts("2026-05-04T13:31:00")))
    bus.publish_tick(_tick("XBA Index", 130_500.0, 3, _ts("2026-05-04T13:31:00")))

    # Ambos os tickers viraram bucket no minuto 31 → 2 bars emitidos.
    assert len(bars) == 2
    by_ticker = {b.ticker: b for b in bars}
    assert by_ticker["WDOA Curncy"].close == 5_120.0
    assert by_ticker["XBA Index"].close == 130_000.0


def test_high_low_track_extremes():
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    agg = BarAggregator(bus, interval_seconds=60)

    base = _ts("2026-05-04T13:30:00")
    prices = [100.0, 105.0, 95.0, 102.0, 98.0, 103.0]
    for i, p in enumerate(prices):
        from datetime import timedelta
        bus.publish_tick(_tick("X", p, 1, base + timedelta(seconds=i * 5)))
    agg.flush()

    assert bars[0].open == 100.0
    assert bars[0].high == 105.0
    assert bars[0].low == 95.0
    assert bars[0].close == 103.0


def test_5_second_intervals():
    bus = MarketDataBus()
    bars: list[Bar] = []
    bus.on_bar(bars.append)
    BarAggregator(bus, interval_seconds=5)

    bus.publish_tick(_tick("X", 100.0, 1, _ts("2026-05-04T13:30:00")))
    bus.publish_tick(_tick("X", 101.0, 1, _ts("2026-05-04T13:30:03")))
    bus.publish_tick(_tick("X", 102.0, 1, _ts("2026-05-04T13:30:06")))  # virou bucket

    assert len(bars) == 1
    assert bars[0].ts_open == _ts("2026-05-04T13:30:00")
    assert bars[0].ts_close == _ts("2026-05-04T13:30:05")
