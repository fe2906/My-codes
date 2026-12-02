"""HistoricalLoader — orquestra cache + feed para barras intradiárias.

Política de fetch:
- Para cada dia no range [start, end], consulta `cache_meta`. Se o dia já
  foi consultado antes, confia no cache.
- O dia atual é sempre re-consultado (pregão em curso → cobertura cresce).
- Dias faltantes são pedidos ao feed e o resultado vai para o cache + ledger.

A consequência prática: backtest do mesmo período não consome quota de novo.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Callable

from data.ingestion.cache import IntradayCache
from data.ingestion.feed import BloombergFeed
from data.ingestion.types import Bar


def _start_of_day_utc(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


def _end_of_day_utc(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc) + timedelta(days=1)


class HistoricalLoader:
    def __init__(
        self,
        feed: BloombergFeed,
        cache: IntradayCache | None = None,
        today_provider: Callable[[], date] = date.today,
    ) -> None:
        self._feed = feed
        self._cache = cache or IntradayCache()
        # Injetável para testes — em produção é date.today() em UTC.
        self._today = today_provider

    def load_range(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        interval_minutes: int = 1,
    ) -> list[Bar]:
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("start/end devem ser tz-aware (use UTC).")
        if start >= end:
            return []

        days_to_check = self._days_in_range(start.date(), end.date())
        already_fetched = self._cache.fetched_dates(
            ticker, interval_minutes, days_to_check[0], days_to_check[-1]
        )
        today = self._today()

        for day in days_to_check:
            # Hoje sempre refaz: pregão em curso, cobertura ainda crescendo.
            if day != today and day in already_fetched:
                continue
            self._fetch_and_cache_day(ticker, day, start, end, interval_minutes)

        return self._cache.get_bars(ticker, start, end, interval_minutes)

    def missing_days(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        interval_minutes: int = 1,
    ) -> list[date]:
        """Dias que ainda não foram consultados (informativo)."""
        days = self._days_in_range(start.date(), end.date())
        already = self._cache.fetched_dates(ticker, interval_minutes, days[0], days[-1])
        today = self._today()
        return [d for d in days if d == today or d not in already]

    # ---------- internos ----------
    def _days_in_range(self, start_d: date, end_d: date) -> list[date]:
        out: list[date] = []
        d = start_d
        while d <= end_d:
            out.append(d)
            d += timedelta(days=1)
        return out

    def _fetch_and_cache_day(
        self,
        ticker: str,
        day: date,
        range_start: datetime,
        range_end: datetime,
        interval_minutes: int,
    ) -> None:
        # Janela do fetch = interseção entre o range pedido e o dia inteiro,
        # para que datas-borda não puxem mais do que o necessário.
        day_start = _start_of_day_utc(day)
        day_end = _end_of_day_utc(day)
        fetch_start = max(range_start, day_start)
        fetch_end = min(range_end, day_end)

        bars = self._feed.historical_intraday_bars(
            ticker, fetch_start, fetch_end, interval_minutes
        )
        self._cache.insert_bars(bars, interval_minutes)
        self._cache.mark_fetched(ticker, day, interval_minutes, len(bars))
