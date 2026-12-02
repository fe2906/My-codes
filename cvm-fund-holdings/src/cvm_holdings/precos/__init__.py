"""Preços das ações: fonte plugável (CSV ou Yahoo Finance) + cache incremental em parquet.

Para usar outro provedor, implemente `FontePrecos.baixar` (ver `base.py`) e registre-o em `criar_fonte`.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from ..config import Config
from ..util import gravar_atomico
from .base import COLUNAS, FontePrecos, vazio
from .csv_local import FonteCSV, ler_arquivo_precos
from .yahoo import FonteYahoo, simbolo_yahoo

__all__ = ["FontePrecos", "FonteCSV", "FonteYahoo", "criar_fonte", "obter_precos", "precos_largos",
           "tickers_das_carteiras", "ler_arquivo_precos", "simbolo_yahoo"]

log = logging.getLogger(__name__)


def criar_fonte(cfg: Config) -> FontePrecos:
    if cfg.precos.fonte == "csv":
        return FonteCSV(cfg.caminho(cfg.precos.arquivo_csv))
    if cfg.precos.fonte == "yahoo":
        return FonteYahoo(cfg.precos.yahoo)
    raise ValueError(f"fonte de preços desconhecida: {cfg.precos.fonte}")


def tickers_das_carteiras(carteiras: pd.DataFrame) -> list[str]:
    """Todos os ativos de TODAS as datas (o backtest precisa dos que já saíram da carteira)."""
    return sorted(carteiras["CD_ATIVO"].dropna().astype(str).str.upper().unique())


def obter_precos(fonte: FontePrecos, tickers: list[str], inicio: date, fim: date,
                 pasta_cache: Path | None = None, dias_validade: int = 1, hoje: date | None = None) -> pd.DataFrame:
    """Preços no formato longo. Fontes remotas usam cache: só baixa ticker novo, janela maior ou dado vencido."""
    if not fonte.usa_cache or pasta_cache is None:
        return fonte.baixar(tickers, inicio, fim)

    arq_dados = pasta_cache / f"precos_{fonte.nome}.parquet"
    arq_meta = pasta_cache / f"precos_{fonte.nome}.json"
    cache = pd.read_parquet(arq_dados) if arq_dados.exists() else vazio()
    meta: dict = json.loads(arq_meta.read_text(encoding="utf-8")) if arq_meta.exists() else {}
    hoje = hoje or date.today()

    def precisa(t: str) -> bool:
        m = meta.get(t)
        if not m:
            return True
        if date.fromisoformat(m["inicio"]) > inicio:
            return True
        vencido = (hoje - date.fromisoformat(m["baixado_em"])).days >= dias_validade
        return date.fromisoformat(m["fim"]) < fim and vencido

    faltam = [t for t in tickers if precisa(t)]
    if faltam:
        log.info("Baixando preços de %d ticker(s) (%s); %d vêm do cache", len(faltam), fonte.nome,
                 len(tickers) - len(faltam))
        novos = fonte.baixar(faltam, inicio, fim)
        cache = pd.concat([cache[~cache["ticker"].isin(faltam)], novos], ignore_index=True)
        for t in faltam:
            meta[t] = {"inicio": inicio.isoformat(), "fim": fim.isoformat(), "baixado_em": hoje.isoformat()}
        pasta_cache.mkdir(parents=True, exist_ok=True)
        cache.to_parquet(arq_dados, index=False)
        gravar_atomico(arq_meta, json.dumps(meta, indent=1).encode("utf-8"))
    sel = cache["ticker"].isin(tickers) & (cache["data"] >= pd.Timestamp(inicio)) & (cache["data"] <= pd.Timestamp(fim))
    return cache[sel][COLUNAS].reset_index(drop=True)


def precos_largos(precos: pd.DataFrame) -> pd.DataFrame:
    """Formato largo (data x ticker), usado pelo estimador."""
    if precos.empty:
        return pd.DataFrame(index=pd.DatetimeIndex([], name="data"))
    largo = precos.pivot_table(index="data", columns="ticker", values="preco", aggfunc="last").sort_index()
    largo.index = pd.to_datetime(largo.index)
    largo.columns.name = None
    return largo


def janela_precos(cfg: Config) -> tuple[date, date]:
    fim = cfg.hoje()
    return fim - timedelta(days=cfg.precos.dias_historico), fim
