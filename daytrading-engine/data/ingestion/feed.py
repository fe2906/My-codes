"""Interface comum para feeds de mercado + um Mock para dev/test sem terminal.

A interface abstrai quem alimenta o MarketDataBus. RealBloombergFeed
(blpapi) é uma implementação; MockBloombergFeed é a outra. Estratégias
e features dependem APENAS do bus, não do feed.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, Tick, TopOfBook
from data.reference.types import IndexMember


class BloombergFeed(ABC):
    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def subscribe(self, tickers: list[str], fields: list[str] | None = None) -> None:
        """Abre subscriptions persistentes. Idempotente — chamar com tickers
        já assinados é no-op (regra: nunca recriar subscription)."""

    @abstractmethod
    def active_tickers(self) -> set[str]: ...

    @abstractmethod
    def historical_intraday_bars(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        interval_minutes: int = 1,
    ) -> list[Bar]: ...

    @abstractmethod
    def historical_intraday_ticks(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[Tick]:
        """Ticks históricos (apenas TRADE) entre [start, end). Usado para
        backtest de microestrutura via VPIN; OBI precisa de book real."""

    @abstractmethod
    def index_members_on(
        self,
        index_ticker: str,
        asof_date: date,
    ) -> list[IndexMember]:
        """Composição do índice na data dada (com pesos)."""


class MockBloombergFeed(BloombergFeed):
    """Feed in-process: usado em testes e em desenvolvimento sem o terminal.

    Não chama blpapi. Tickers/barras são empurrados pelo teste via
    `push_tick`/`push_bar`/`push_top_of_book`.
    """

    def __init__(self, bus: MarketDataBus) -> None:
        self._bus = bus
        self._running = False
        self._subscribed: set[str] = set()
        self._historical: dict[str, list[Bar]] = {}
        self._historical_ticks: dict[str, list[Tick]] = {}
        self._index_members: dict[tuple[str, date], list[IndexMember]] = {}

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False

    def subscribe(self, tickers: list[str], fields: list[str] | None = None) -> None:
        if not self._running:
            raise RuntimeError("Feed não foi iniciado (chame start() primeiro).")
        # Idempotente: só adiciona o que ainda não está assinado.
        self._subscribed.update(tickers)

    def active_tickers(self) -> set[str]:
        return set(self._subscribed)

    def historical_intraday_bars(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        interval_minutes: int = 1,
    ) -> list[Bar]:
        return [
            b for b in self._historical.get(ticker, [])
            if start <= b.ts_open < end
        ]

    def historical_intraday_ticks(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[Tick]:
        return [
            t for t in self._historical_ticks.get(ticker, [])
            if start <= t.ts < end
        ]

    def seed_historical_ticks(self, ticker: str, ticks: list[Tick]) -> None:
        self._historical_ticks[ticker] = list(ticks)

    # ---------- helpers de teste ----------
    def push_tick(self, tick: Tick) -> None:
        if tick.ticker not in self._subscribed:
            raise RuntimeError(
                f"Mock recebeu tick para ticker não-assinado: {tick.ticker!r}"
            )
        self._bus.publish_tick(tick)

    def push_bar(self, bar: Bar) -> None:
        if bar.ticker not in self._subscribed:
            raise RuntimeError(
                f"Mock recebeu bar para ticker não-assinado: {bar.ticker!r}"
            )
        self._bus.publish_bar(bar)

    def push_top_of_book(self, tob: TopOfBook) -> None:
        if tob.ticker not in self._subscribed:
            raise RuntimeError(
                f"Mock recebeu book para ticker não-assinado: {tob.ticker!r}"
            )
        self._bus.publish_top_of_book(tob)

    def seed_historical(self, ticker: str, bars: list[Bar]) -> None:
        self._historical[ticker] = list(bars)

    def seed_index_members(
        self,
        index_ticker: str,
        asof_date: date,
        members: list[IndexMember],
    ) -> None:
        self._index_members[(index_ticker, asof_date)] = list(members)

    def index_members_on(
        self,
        index_ticker: str,
        asof_date: date,
    ) -> list[IndexMember]:
        return list(self._index_members.get((index_ticker, asof_date), []))
