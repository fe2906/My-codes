"""Estado da conta durante o pregão.

`current_aum` agrega P&L realizado e não-realizado em cima do AUM de abertura.
No flatten-at-EOD, o not-realized vai a zero por construção (não há posição
overnight).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from account.store import AccountStore


@dataclass
class AccountState:
    session_date: date
    opening_aum: float
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0

    @property
    def current_aum(self) -> float:
        return self.opening_aum + self.realized_pnl + self.unrealized_pnl

    @property
    def closing_aum(self) -> float:
        # Após flatten-at-EOD, unrealized é zero por invariante.
        return self.opening_aum + self.realized_pnl


def load_account_state(
    *,
    default_aum: float,
    store: AccountStore | None = None,
    session_date: date | None = None,
) -> AccountState:
    s = store or AccountStore()
    sd = session_date or date.today()
    opening = s.get_or_create_opening_aum(sd, default_aum=default_aum)
    return AccountState(session_date=sd, opening_aum=opening)
