"""CompositeRegimeFilter — combina múltiplos filtros (HMM, TDA, ...).

Política AND por default: estratégia opera só se TODOS os filtros aprovam.
Esse modo é o conservador — qualquer um veta a entrada. Para exigir
*qualquer um* aprovando, use `mode="any"`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class _GateLike(Protocol):
    def can_trade(self, ticker: str) -> bool: ...


@dataclass
class CompositeRegimeFilter:
    filters: list[_GateLike]
    mode: str = "all"            # "all" (AND) | "any" (OR)

    def __post_init__(self) -> None:
        if self.mode not in ("all", "any"):
            raise ValueError(f"mode {self.mode!r} desconhecido")

    def can_trade(self, ticker: str) -> bool:
        if not self.filters:
            return True   # nada para vetar
        if self.mode == "any":
            return any(f.can_trade(ticker) for f in self.filters)
        return all(f.can_trade(ticker) for f in self.filters)
