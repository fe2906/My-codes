"""Estado persistido entre execuções (data do último download do cadastro e de cada etapa)."""
from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path

from .util import gravar_atomico

PADRAO: dict = {"marcos": {}}


def carregar(caminho: Path) -> dict:
    estado = copy.deepcopy(PADRAO)   # cópia profunda: nunca compartilhar listas/dicts com PADRAO
    if caminho.exists():
        with open(caminho, encoding="utf-8") as f:
            estado.update(json.load(f))
    estado.setdefault("marcos", {})
    return estado


def salvar(caminho: Path, estado: dict) -> None:
    gravar_atomico(caminho, json.dumps(estado, indent=2, ensure_ascii=False, default=str).encode("utf-8"))


def marcar(estado: dict, chave: str, quando: datetime | None = None) -> None:
    estado["marcos"][chave] = (quando or datetime.now()).isoformat(timespec="seconds")


def idade_dias(estado: dict, chave: str, agora: datetime | None = None) -> float | None:
    valor = estado["marcos"].get(chave)
    if not valor:
        return None
    try:
        return ((agora or datetime.now()) - datetime.fromisoformat(valor)).total_seconds() / 86400
    except ValueError:
        return None
