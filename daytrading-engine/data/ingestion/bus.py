"""MarketDataBus — único ponto de leitura de mercado em memória.

Estratégias e features consultam SEMPRE este bus, NUNCA chamam blpapi
diretamente. As subscriptions BLPAPI são abertas uma única vez (Camada
1) e mantidas pela vida do processo; este bus é o estado mais recente
alimentado pelos eventos do streaming.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Callable

from data.ingestion.types import Bar, Tick, TopOfBook

TickCallback = Callable[[Tick], None]
BarCallback = Callable[[Bar], None]
BookCallback = Callable[[TopOfBook], None]


class MarketDataBus:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._last_tick: dict[str, Tick] = {}
        self._last_bar: dict[str, Bar] = {}
        self._top_of_book: dict[str, TopOfBook] = {}
        self._tick_subs: dict[str | None, list[TickCallback]] = defaultdict(list)
        self._bar_subs: dict[str | None, list[BarCallback]] = defaultdict(list)
        self._book_subs: dict[str | None, list[BookCallback]] = defaultdict(list)

    # ---------- ingest (chamado pelo feed) ----------
    def publish_tick(self, tick: Tick) -> None:
        with self._lock:
            self._last_tick[tick.ticker] = tick
            subs = list(self._tick_subs[None]) + list(self._tick_subs[tick.ticker])
        for cb in subs:
            cb(tick)

    def publish_bar(self, bar: Bar) -> None:
        with self._lock:
            self._last_bar[bar.ticker] = bar
            subs = list(self._bar_subs[None]) + list(self._bar_subs[bar.ticker])
        for cb in subs:
            cb(bar)

    def publish_top_of_book(self, tob: TopOfBook) -> None:
        with self._lock:
            self._top_of_book[tob.ticker] = tob
            subs = list(self._book_subs[None]) + list(self._book_subs[tob.ticker])
        for cb in subs:
            cb(tob)

    # ---------- snapshot (chamado por estratégias/features) ----------
    def latest_tick(self, ticker: str) -> Tick | None:
        with self._lock:
            return self._last_tick.get(ticker)

    def latest_bar(self, ticker: str) -> Bar | None:
        with self._lock:
            return self._last_bar.get(ticker)

    def top_of_book(self, ticker: str) -> TopOfBook | None:
        with self._lock:
            return self._top_of_book.get(ticker)

    def known_tickers(self) -> set[str]:
        with self._lock:
            return set(self._last_tick) | set(self._last_bar) | set(self._top_of_book)

    # ---------- pub/sub para reagir a updates ----------
    def on_tick(self, callback: TickCallback, ticker: str | None = None) -> None:
        with self._lock:
            self._tick_subs[ticker].append(callback)

    def on_bar(self, callback: BarCallback, ticker: str | None = None) -> None:
        with self._lock:
            self._bar_subs[ticker].append(callback)

    def on_top_of_book(self, callback: BookCallback, ticker: str | None = None) -> None:
        with self._lock:
            self._book_subs[ticker].append(callback)
