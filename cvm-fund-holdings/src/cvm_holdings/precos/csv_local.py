"""Fonte de preços a partir de um arquivo CSV (qualquer provedor exportado para o formato abaixo).

Dois formatos aceitos (detectados pelo cabeçalho; separador `,` ou `;`, decimal com ponto):
  - largo: primeira coluna `data`, uma coluna por ticker        ->  data,PETR4,VALE3,AAPL US
  - longo: colunas `data`, `ticker`, `preco` (em qualquer ordem)  ->  data,ticker,preco
Datas em ISO (AAAA-MM-DD). Células vazias = sem preço naquele dia.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from .base import FontePrecos, vazio


def ler_arquivo_precos(caminho: Path | str) -> pd.DataFrame:
    df = pd.read_csv(caminho, sep=None, engine="python")
    colunas = {c.lower().strip(): c for c in df.columns}
    if {"data", "ticker", "preco"} <= set(colunas):
        longo = df.rename(columns={colunas["data"]: "data", colunas["ticker"]: "ticker", colunas["preco"]: "preco"})
        longo = longo[["ticker", "data", "preco"]]
    else:
        primeira = df.columns[0]
        longo = df.melt(id_vars=primeira, var_name="ticker", value_name="preco").rename(columns={primeira: "data"})
    longo["ticker"] = longo["ticker"].astype(str).str.strip().str.upper()
    longo["data"] = pd.to_datetime(longo["data"], errors="coerce")
    longo["preco"] = pd.to_numeric(longo["preco"], errors="coerce")
    longo = longo.dropna(subset=["data", "preco"])
    return longo[longo["preco"] > 0][["ticker", "data", "preco"]].reset_index(drop=True)


class FonteCSV(FontePrecos):
    nome = "csv"
    usa_cache = False

    def __init__(self, arquivo: Path | str):
        self.arquivo = Path(arquivo)
        self._dados: pd.DataFrame | None = None

    def baixar(self, tickers: list[str], inicio: date, fim: date) -> pd.DataFrame:
        if not self.arquivo.exists():
            raise FileNotFoundError(f"arquivo de preços não encontrado: {self.arquivo}")
        if self._dados is None:
            self._dados = ler_arquivo_precos(self.arquivo)
        d = self._dados
        if not tickers:
            return vazio()
        filtro = d["ticker"].isin({t.upper() for t in tickers}) \
            & (d["data"] >= pd.Timestamp(inicio)) & (d["data"] <= pd.Timestamp(fim))
        return d[filtro].reset_index(drop=True)
