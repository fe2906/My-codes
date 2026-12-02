"""Contrato das fontes de preço.

Uma fonte recebe os códigos como aparecem nas carteiras da CVM ("PETR4", "TAEE11", "AAPL US") e devolve um
DataFrame "longo" com as colunas `ticker`, `data`, `preco`, em que `ticker` é o MESMO código recebido.
Os preços devem ser ajustados por proventos e desdobramentos (retorno total), porque a cota do fundo
incorpora os dividendos recebidos: com preço sem ajuste, a data ex vira um retorno negativo que a cota não tem.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

import pandas as pd

COLUNAS = ["ticker", "data", "preco"]


class FontePrecos(ABC):
    nome: str = "base"
    usa_cache: bool = True   # fontes remotas guardam o que baixaram; arquivo local é lido direto

    @abstractmethod
    def baixar(self, tickers: list[str], inicio: date, fim: date) -> pd.DataFrame:
        """Preços diários de `tickers` entre `inicio` e `fim` (inclusive), no formato de `COLUNAS`."""


def vazio() -> pd.DataFrame:
    return pd.DataFrame({"ticker": pd.Series(dtype=str), "data": pd.Series(dtype="datetime64[ns]"),
                         "preco": pd.Series(dtype=float)})
