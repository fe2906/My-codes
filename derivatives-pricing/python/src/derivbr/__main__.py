"""Linha de comando: python -m derivbr --config python/config.yaml [--offline] [--data AAAA-MM-DD]"""
from __future__ import annotations

import argparse
import logging
import sys

from .demo import executar


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="derivbr", description="Demonstração da biblioteca de precificação")
    p.add_argument("--config", default="python/config.yaml")
    p.add_argument("--offline", action="store_true", help="não tenta baixar a curva da B3 (usa a sintética)")
    p.add_argument("--data", help="data-base AAAA-MM-DD (padrão: config)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    try:
        executar(args.config, offline=args.offline, data=args.data)
    except Exception:  # noqa: BLE001 (mensagem clara para quem roda pelo .bat)
        logging.exception("a demonstração falhou")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
