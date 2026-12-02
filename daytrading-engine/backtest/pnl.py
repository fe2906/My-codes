"""P&L tracker com average cost basis + fees separados.

Realized P&L (gross) é creditado quando uma posição é reduzida ou invertida.
Fees vêm preenchidos no `Fill.fees` pelo backtester (o tracker apenas lê)
e são contabilizados como custo independente para preservar visibilidade
no reporting (gross vs net).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from execution.base import Fill, OrderSide


class PnlTracker:
    def __init__(self, point_values: dict[str, float]) -> None:
        self._point_values = dict(point_values)
        self._position: dict[str, int] = defaultdict(int)
        self._avg_cost: dict[str, float] = defaultdict(float)
        self._realized_by_day: dict[date, float] = defaultdict(float)
        self._realized_by_strategy: dict[str, float] = defaultdict(float)
        self._fees_by_day: dict[date, float] = defaultdict(float)
        self._fees_by_strategy: dict[str, float] = defaultdict(float)

    def on_fill(self, fill: Fill) -> tuple[float, float]:
        """Aplica o fill. Retorna (gross_realized, fee_paid). Ambos já
        contabilizados nos agregados internos."""
        ticker = fill.ticker
        signed_qty = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
        cur_pos = self._position[ticker]
        cur_avg = self._avg_cost[ticker]
        pv = self._point_values.get(ticker)
        if pv is None:
            raise KeyError(f"point_value desconhecido para {ticker!r}")

        realized = 0.0

        if cur_pos == 0:
            new_pos = signed_qty
            new_avg = fill.price
        elif (cur_pos > 0 and signed_qty > 0) or (cur_pos < 0 and signed_qty < 0):
            new_pos = cur_pos + signed_qty
            new_avg = (cur_pos * cur_avg + signed_qty * fill.price) / new_pos
        else:
            closing_qty = min(abs(signed_qty), abs(cur_pos))
            if cur_pos > 0:
                pnl_per_unit = fill.price - cur_avg
            else:
                pnl_per_unit = cur_avg - fill.price
            realized = pnl_per_unit * closing_qty * pv
            new_pos = cur_pos + signed_qty
            if abs(signed_qty) > abs(cur_pos):
                new_avg = fill.price
            else:
                new_avg = cur_avg if new_pos != 0 else 0.0

        self._position[ticker] = new_pos
        self._avg_cost[ticker] = new_avg

        day = fill.timestamp.date()
        sid = fill.strategy_id or "__unknown__"
        if realized != 0.0:
            self._realized_by_day[day] += realized
            self._realized_by_strategy[sid] += realized

        fee = float(fill.fees or 0.0)
        if fee != 0.0:
            self._fees_by_day[day] += fee
            self._fees_by_strategy[sid] += fee

        return realized, fee

    @property
    def positions(self) -> dict[str, int]:
        return {t: q for t, q in self._position.items() if q != 0}

    @property
    def realized_by_day(self) -> dict[date, float]:
        return dict(self._realized_by_day)

    @property
    def realized_by_strategy(self) -> dict[str, float]:
        return dict(self._realized_by_strategy)

    @property
    def fees_by_day(self) -> dict[date, float]:
        return dict(self._fees_by_day)

    @property
    def fees_by_strategy(self) -> dict[str, float]:
        return dict(self._fees_by_strategy)

    @property
    def total_realized_gross(self) -> float:
        return sum(self._realized_by_day.values())

    @property
    def total_fees(self) -> float:
        return sum(self._fees_by_day.values())
