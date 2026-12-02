"""Universos negociáveis: lista de tickers Bloomberg que compartilha mercado.

Dois tipos suportados:
- `StaticUniverse` — lista fixa em yaml (ex.: futures_br = [WDO, WIN]).
- `IndexMembersUniverse` — constituintes de um índice (IBX, NDX), resolvidos
  via `IndexMembershipProvider`.

Universo dinâmico SEM provider configurado retorna lista vazia (decisão
consciente: não falha, mas membership_on(date) == [] sinaliza ausência de
composição — o caller decide se isso é erro no contexto dele).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from data.reference.membership import IndexMembershipProvider

DEFAULT_PATH = Path(__file__).resolve().parent / "universes.yaml"


class Universe(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def market(self) -> str:
        """Code do MarketSpec (B3, XNAS, ...)."""

    @abstractmethod
    def members_on(self, asof_date: date) -> list[str]:
        """Tickers Bloomberg que compõem o universo na data dada."""


@dataclass(frozen=True)
class StaticUniverse(Universe):
    _name: str
    _market: str
    _members: tuple[str, ...]

    @property
    def name(self) -> str: return self._name

    @property
    def market(self) -> str: return self._market

    def members_on(self, asof_date: date) -> list[str]:
        return list(self._members)


class IndexMembersUniverse(Universe):
    def __init__(
        self,
        name: str,
        market: str,
        index_bbg_ticker: str,
        provider: IndexMembershipProvider | None = None,
    ) -> None:
        self._name = name
        self._market = market
        self._index = index_bbg_ticker
        self._provider = provider

    @property
    def name(self) -> str: return self._name

    @property
    def market(self) -> str: return self._market

    @property
    def index_bbg_ticker(self) -> str: return self._index

    def members_on(self, asof_date: date) -> list[str]:
        if self._provider is None:
            return []
        members = self._provider.get_members(self._index, asof_date)
        return list(members) if members is not None else []


def load_universes(
    path: Path | None = None,
    *,
    membership_provider: IndexMembershipProvider | None = None,
) -> dict[str, Universe]:
    """Carrega `universes.yaml`. `membership_provider` é injetado em todos
    os universos dinâmicos (mesmo provider, diferentes índices)."""
    p = Path(path) if path else DEFAULT_PATH
    with p.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    out: dict[str, Universe] = {}
    for name, cfg in (raw.get("universes") or {}).items():
        type_ = cfg.get("type")
        market = cfg["market"]
        if type_ == "static":
            out[name] = StaticUniverse(
                _name=name, _market=market,
                _members=tuple(cfg.get("members") or []),
            )
        elif type_ == "index_members":
            out[name] = IndexMembersUniverse(
                name=name, market=market,
                index_bbg_ticker=cfg["index_bbg_ticker"],
                provider=membership_provider,
            )
        else:
            raise ValueError(f"universo {name!r}: type {type_!r} desconhecido")
    return out


@lru_cache(maxsize=1)
def default_universes_static_only() -> dict[str, Universe]:
    """Carrega só os universos estáticos (sem provider). Conveniente para
    dev/test que precisa de futures_br sem ainda ter index membership."""
    return {
        n: u for n, u in load_universes().items()
        if isinstance(u, StaticUniverse)
    }
