"""Reset manual do AUM (PAPER apenas).

Uso:
    python scripts/reset_aum.py 150000 --notes "deposito teste"
    python scripts/reset_aum.py 150000 --force          # pula confirmacao
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from account.store import AccountStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Reset manual do AUM (PAPER apenas).")
    parser.add_argument("new_aum", type=float, help="Novo AUM em BRL")
    parser.add_argument("--notes", default="", help="Motivo do reset")
    parser.add_argument("--force", action="store_true", help="Pula confirmacao interativa")
    args = parser.parse_args()

    store = AccountStore()
    last = store.load_last_closing_aum()

    print(f"Novo AUM: R$ {args.new_aum:,.2f}")
    if last is not None:
        prev_date, prev_aum = last
        print(f"Ultimo fechamento: R$ {prev_aum:,.2f} em {prev_date.isoformat()}")
    else:
        print("Sem historico anterior — primeiro registro.")

    if not args.force:
        try:
            ans = input("Confirma reset? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelado.")
            return 1
        if ans != "y":
            print("Cancelado.")
            return 1

    store.manual_reset(args.new_aum, notes=args.notes)
    print("AUM resetado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
