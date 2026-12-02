"""PaperExecutor — interface mínima (Fase 1).

Por enquanto: executa a ordem ao `reference_price` e mantém posição/fills
em memória. Slippage realista, latência e custos B3 entram na Fase 4.

`on_fill` é callback opcional invocado a cada fill — usado pelo runner
live para persistir em SQLite via `FillsStore`. Em backtest, fica None
(BacktestResult já tem fills em memória).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from execution.base import BaseExecutor, Fill, Order

FillCallback = Callable[[Fill], None]


class PaperExecutor(BaseExecutor):
    def __init__(self, on_fill: FillCallback | None = None) -> None:
        self._positions: dict[str, int] = {}
        self._fills: list[Fill] = []
        self._next_order_seq = 1
        self._on_fill = on_fill

    def submit_order(self, order: Order) -> Fill:
        if order.reference_price is None:
            raise ValueError(
                "PaperExecutor requer Order.reference_price até o módulo de "
                "slippage entrar (Fase 4)."
            )
        order_id = f"PAPER-{self._next_order_seq:08d}"
        self._next_order_seq += 1

        signed_qty = order.quantity if order.side.value == "buy" else -order.quantity
        self._positions[order.ticker] = self._positions.get(order.ticker, 0) + signed_qty

        fill = Fill(
            order_id=order_id,
            ticker=order.ticker,
            side=order.side,
            quantity=order.quantity,
            price=order.reference_price,
            timestamp=datetime.now(timezone.utc),
            strategy_id=order.strategy_id,
        )
        self._fills.append(fill)
        if self._on_fill is not None:
            try:
                self._on_fill(fill)
            except Exception as e:
                # Persistência falhar não pode quebrar o fill em si. O fill
                # já está em memória; logar e seguir é mais seguro.
                print(f"[PaperExecutor] on_fill callback raised: {e!r}")
        return fill

    def cancel_order(self, order_id: str) -> bool:
        # Fills são síncronos no paper trivial — nada a cancelar.
        return False

    def get_position(self, ticker: str) -> int:
        return self._positions.get(ticker, 0)

    def current_positions(self) -> dict[str, int]:
        return {t: q for t, q in self._positions.items() if q != 0}

    def get_fills(self) -> list[Fill]:
        return list(self._fills)

    def set_on_fill(self, callback: FillCallback | None) -> None:
        """Define/troca o observer de fills. Útil para wire-up pós-construção."""
        self._on_fill = callback
