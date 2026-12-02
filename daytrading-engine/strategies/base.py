"""Interface comum de estratégia + tipo de sinal emitido.

Estratégias consultam o `MarketDataBus` (read-only) e, em resposta a um
evento `Bar`, podem emitir um `Signal`. NUNCA chamam executor diretamente —
isso é responsabilidade do meta-modelo + risk overlay (Camadas 4–5) ou,
no backtester atual, do próprio motor.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar


class SignalType(str, Enum):
    LONG = "long"
    SHORT = "short"
    FLAT = "flat"


@dataclass(frozen=True)
class Signal:
    strategy_id: str
    timestamp: datetime
    target_ticker: str
    signal: SignalType
    confidence: float = 1.0
    features_triggered: dict = field(default_factory=dict)


class Strategy(ABC):
    """Subclasses implementam `id` e `on_bar` (e opcionalmente `on_session_end`).

    `on_bar` pode retornar:
    - `None` ou `[]` — sem signal nesse bar.
    - Um único `Signal` — caso comum (1 ticker, 1 sinal).
    - `list[Signal]` — caso de pairs/multi-perna (1 sinal por ticker afetado).
    """

    @property
    @abstractmethod
    def id(self) -> str: ...

    def bind(self, bus: MarketDataBus) -> None:
        """Chamado uma vez no boot. Estratégia pode guardar referência ao bus."""
        self._bus = bus

    @abstractmethod
    def on_bar(self, bar: Bar) -> "Signal | list[Signal] | None": ...

    def on_session_end(self, session_date) -> None:
        """Chamado no flatten-at-EOD. Estratégia pode resetar buffers diários."""
        return


def normalize_signals(emitted) -> list[Signal]:
    """Wrapping defensivo do retorno de `on_bar` em lista. Aceita None,
    Signal, ou iterable de Signal."""
    if emitted is None:
        return []
    if isinstance(emitted, Signal):
        return [emitted]
    return list(emitted)
