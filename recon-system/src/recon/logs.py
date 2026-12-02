"""Configuração de logging: console + arquivo opcional (UTF-8)."""
from __future__ import annotations

import logging
from pathlib import Path

FORMATO = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def configurar_logging(arquivo: Path | None = None, nivel: int = logging.INFO) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if arquivo:
        Path(arquivo).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(arquivo, encoding="utf-8"))
    logging.basicConfig(level=nivel, format=FORMATO, handlers=handlers, force=True)
