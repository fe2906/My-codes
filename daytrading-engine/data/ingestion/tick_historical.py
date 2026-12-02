"""TickHistoricalLoader — espelho do `HistoricalLoader` para ticks.

Mesmo padrão: gap detection por dia via `tick_cache_meta`. Hoje sempre
re-fetched (pregão em curso); datas passadas confiam no cache.

Particularidade: `IntradayTickRequest` da Bloomberg tem limite mais
agressivo de tamanho de resposta (~10MB por request). Para tickers
muito ativos em sessões longas, fetchar dia inteiro pode estourar.
Para começar, fetchamos por dia; se virar problema, parte-se em janelas
menores.

Robustez: cada dia é fetched com retry leve (até 2 tentativas). Falha
duas vezes seguidas marca o dia como skipped no log e segue — não
bloqueia o range inteiro. Isso casa com o comportamento de timeout em
`bloomberg_feed.historical_intraday_ticks`.
"""
from __future__ import annotations

import sys
import time as _time
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable

from data.ingestion.feed import BloombergFeed
from data.ingestion.tick_cache import IntradayTickCache
from data.ingestion.types import Tick


def _start_of_day_utc(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


def _end_of_day_utc(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc) + timedelta(days=1)


class TickHistoricalLoader:
    def __init__(
        self,
        feed: BloombergFeed,
        cache: IntradayTickCache | None = None,
        today_provider: Callable[[], date] = date.today,
        max_retries: int = 1,
        verbose: bool = True,
    ) -> None:
        self._feed = feed
        self._cache = cache or IntradayTickCache()
        self._today = today_provider
        self._max_retries = max_retries
        self._verbose = verbose

    def load_range(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[Tick]:
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("start/end devem ser tz-aware (use UTC).")
        if start >= end:
            return []

        days = self._days_in_range(start.date(), end.date())
        already = self._cache.fetched_dates(ticker, days[0], days[-1])
        today = self._today()
        for day in days:
            if day != today and day in already:
                continue
            # Pula fins de semana — Bloomberg não tem ticks e isso só
            # gasta round-trips/quota.
            if day.weekday() >= 5:
                self._cache.mark_fetched(ticker, day, 0)
                continue
            self._fetch_and_cache_day(ticker, day, start, end)
        return self._cache.get_ticks(ticker, start, end)

    def missing_days(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[date]:
        days = self._days_in_range(start.date(), end.date())
        already = self._cache.fetched_dates(ticker, days[0], days[-1])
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

    def _log(self, msg: str) -> None:
        if not self._verbose:
            return
        print(msg, flush=True, file=sys.stdout)

    def _fetch_and_cache_day(
        self,
        ticker: str,
        day: date,
        range_start: datetime,
        range_end: datetime,
    ) -> None:
        day_start = _start_of_day_utc(day)
        day_end = _end_of_day_utc(day)
        fetch_start = max(range_start, day_start)
        fetch_end = min(range_end, day_end)
        attempt = 0
        last_err: Exception | None = None
        while attempt <= self._max_retries:
            t0 = _time.monotonic()
            try:
                self._log(f"  [tick] fetch {ticker} {day} (attempt {attempt+1})")
                ticks = self._feed.historical_intraday_ticks(
                    ticker, fetch_start, fetch_end
                )
                self._cache.insert_ticks(ticks)
                self._cache.mark_fetched(ticker, day, len(ticks))
                elapsed = _time.monotonic() - t0
                self._log(
                    f"  [tick] {ticker} {day}: {len(ticks):>8} ticks in "
                    f"{elapsed:5.1f}s"
                )
                return
            except Exception as exc:
                last_err = exc
                elapsed = _time.monotonic() - t0
                self._log(
                    f"  [tick] FAIL {ticker} {day} after {elapsed:.1f}s: "
                    f"{type(exc).__name__}: {exc}"
                )
                attempt += 1
                if attempt <= self._max_retries:
                    _time.sleep(2.0)
        self._log(
            f"  [tick] SKIP {ticker} {day} — {self._max_retries+1} tentativas "
            f"falharam, último erro: {last_err}"
        )
