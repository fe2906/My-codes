"""Resultado de um backtest. Métricas avançadas (Sharpe, Sortino, MFE/MAE)
ficam para a Camada 7 (dashboard / análise) — aqui só os agregados básicos.

P&L é reportado em duas camadas: gross (sem fees) e net (com fees). Isso
permite isolar o que veio da estratégia vs o que foi comido pelos custos.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from execution.base import Fill
from strategies.base import Signal


@dataclass
class BacktestResult:
    fills: list[Fill] = field(default_factory=list)
    # Todos os signals emitidos pelas estratégias durante o backtest, em
    # ordem cronológica. Inclusive os que viraram FLAT ou ficaram sem
    # alteração de posição. Útil para treinar o meta-modelo offline.
    emitted_signals: list[Signal] = field(default_factory=list)
    realized_by_day: dict[date, float] = field(default_factory=dict)        # gross
    realized_by_strategy: dict[str, float] = field(default_factory=dict)    # gross
    fees_by_day: dict[date, float] = field(default_factory=dict)
    fees_by_strategy: dict[str, float] = field(default_factory=dict)
    starting_aum: float = 0.0
    final_position: dict[str, int] = field(default_factory=dict)

    @property
    def gross_pnl(self) -> float:
        return sum(self.realized_by_day.values())

    @property
    def total_fees(self) -> float:
        return sum(self.fees_by_day.values())

    @property
    def total_pnl(self) -> float:
        return self.gross_pnl - self.total_fees

    @property
    def ending_aum(self) -> float:
        return self.starting_aum + self.total_pnl

    @property
    def num_fills(self) -> int:
        return len(self.fills)

    @property
    def num_sessions(self) -> int:
        return len(set(self.realized_by_day) | set(self.fees_by_day))

    def equity_curve(self) -> list[tuple[date, float]]:
        """[(data, equity_net)] — equity já líquida de fees."""
        equity = self.starting_aum
        out: list[tuple[date, float]] = []
        days = sorted(set(self.realized_by_day) | set(self.fees_by_day))
        for d in days:
            net = self.realized_by_day.get(d, 0.0) - self.fees_by_day.get(d, 0.0)
            equity += net
            out.append((d, equity))
        return out
