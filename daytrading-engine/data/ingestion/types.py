"""Estruturas básicas que circulam pelo MarketDataBus."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class TickType(str, Enum):
    TRADE = "trade"
    BID = "bid"
    ASK = "ask"


@dataclass(frozen=True)
class Tick:
    ticker: str
    ts: datetime              # tz-aware, UTC
    tick_type: TickType
    price: float
    size: int = 0


@dataclass(frozen=True)
class Bar:
    ticker: str
    ts_open: datetime         # tz-aware, UTC
    ts_close: datetime        # tz-aware, UTC
    open: float
    high: float
    low: float
    close: float
    volume: int
    num_events: int = 0


@dataclass(frozen=True)
class TopOfBook:
    ticker: str
    ts: datetime              # tz-aware, UTC
    bid: float | None
    bid_size: int | None
    ask: float | None
    ask_size: int | None

    @property
    def mid(self) -> float | None:
        if self.bid is None or self.ask is None:
            return None
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self) -> float | None:
        if self.bid is None or self.ask is None:
            return None
        return self.ask - self.bid
