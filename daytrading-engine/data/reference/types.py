"""Estruturas de dados de referência (não-mercado): composição de índice etc."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IndexMember:
    ticker: str          # bbg ticker como vem da Bloomberg (ex.: "PETR4 BZ Equity")
    weight_pct: float    # percentual do índice na data
