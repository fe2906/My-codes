"""Interface (Protocol) para resolução de composição de índice em uma data.

Subfase 1.5.C define apenas o contrato. Subfase 1.5.D implementa a versão
real (DuckDB cache + BLPAPI `INDX_MWEIGHT_HIST`). Aqui também vive um
provider in-memory útil para testes e dev sem terminal Bloomberg.

Por que está em `data/reference/` e não em `config/`: composição de índice
é dado de mercado (varia diariamente, vem da Bloomberg), não config estática.
"""
from __future__ import annotations

from datetime import date
from typing import Protocol


class IndexMembershipProvider(Protocol):
    def get_members(self, index_ticker: str, asof_date: date) -> list[str] | None:
        """Lista de bbg_tickers que compõem `index_ticker` na data dada.

        Retorna None se a composição não está cacheada (não inferir vazio
        com tem-dados — distinção importante para o loader saber se precisa
        disparar fetch).
        """
        ...


class InMemoryMembershipProvider:
    """Provider em memória para testes e desenvolvimento sem terminal."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, date], list[str]] = {}

    def seed(self, index_ticker: str, asof_date: date, members: list[str]) -> None:
        self._data[(index_ticker, asof_date)] = list(members)

    def get_members(self, index_ticker: str, asof_date: date) -> list[str] | None:
        v = self._data.get((index_ticker, asof_date))
        return list(v) if v is not None else None
