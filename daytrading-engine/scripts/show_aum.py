"""Mostra o estado atual do AUM e a trilha de auditoria recente."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from account.store import AccountStore  # noqa: E402


def main() -> int:
    store = AccountStore()
    last = store.load_last_closing_aum()
    if last is None:
        print("Sem historico de AUM.")
        print("Default vem de config/risk_limits.yaml (R$ 100.000).")
    else:
        prev_date, prev_aum = last
        print(f"Ultimo fechamento: R$ {prev_aum:,.2f} em {prev_date.isoformat()}")

    print("\nUltimos eventos de auditoria:")
    for ts, user, event, prev_aum, new_aum, notes in store.audit_trail(limit=10):
        prev_str = f"R$ {prev_aum:,.2f}" if prev_aum is not None else "-"
        notes_str = f" ({notes})" if notes else ""
        print(f"  {ts} | {user} | {event:14s} | {prev_str:>14s} → R$ {new_aum:,.2f}{notes_str}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
