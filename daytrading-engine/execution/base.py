"""Interface comum para executores (PAPER e LIVE).

A interface vive aqui — fora de paper.py e emsx.py — para que o router
possa tipar `BaseExecutor` sem precisar importar nenhum dos dois.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


@dataclass(frozen=True)
class Order:
    ticker: str
    side: OrderSide
    quantity: int
    order_type: OrderType = OrderType.MARKET
    limit_price: float | None = None
    # Preço de referência do book no momento da decisão. Usado pelo
    # PaperExecutor como base para slippage simulado (Fase 4).
    reference_price: float | None = None
    strategy_id: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Fill:
    order_id: str
    ticker: str
    side: OrderSide
    quantity: int
    price: float
    timestamp: datetime
    fees: float = 0.0
    strategy_id: str | None = None
    # UUID do paper-run que produziu o fill. Permite que `extract_trades`
    # zere a posição interna entre runs (sem isso, fills "soltos" de um run
    # abortado se cruzam com fills do run seguinte e geram trades fantasma).
    # None em backtest e em fills antigos pré-migração.
    paper_run_id: str | None = None


class BaseExecutor(ABC):
    @abstractmethod
    def submit_order(self, order: Order) -> Fill: ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> bool: ...

    @abstractmethod
    def get_position(self, ticker: str) -> int: ...

    @abstractmethod
    def current_positions(self) -> dict[str, int]:
        """Retorna apenas posições não-zero. Usado pelo flatten-at-EOD."""
