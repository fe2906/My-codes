"""Gera os dados sintéticos de exemplo em exemplos/ (atalho para `python -m risk_engine gerar-dados`)."""
from __future__ import annotations

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from risk_engine.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(["--config", str(RAIZ / "config" / "config.yaml"), "gerar-dados", "--forcar", *sys.argv[1:]]))
