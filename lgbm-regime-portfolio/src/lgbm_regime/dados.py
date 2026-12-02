"""Carga dos preços e separação entre benchmarks e universo negociável."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .config import Config

log = logging.getLogger(__name__)


@dataclass
class DadosMercado:
    precos: pd.DataFrame          # todas as colunas a partir de data_inicio
    benchmarks: pd.DataFrame      # colunas de benchmark existentes no arquivo
    universo: list[str]           # ativos negociáveis com algum dado


def ler_arquivo_precos(caminho: Path) -> pd.DataFrame:
    """Lê CSV ou Excel com a data na primeira coluna; ordena e remove colunas duplicadas."""
    if not caminho.exists():
        raise FileNotFoundError(f"arquivo de preços não encontrado: {caminho}")
    if caminho.suffix.lower() in {".xlsx", ".xls"}:
        df = pd.read_excel(caminho, index_col=0, parse_dates=True)
    else:
        df = pd.read_csv(caminho, index_col=0, parse_dates=True)
    df.index = pd.to_datetime(df.index)
    df = df.sort_index()
    if df.columns.duplicated().any():
        log.warning("colunas duplicadas no arquivo de preços: mantendo a primeira ocorrência")
        df = df.loc[:, ~df.columns.duplicated()]
    return df


def carregar_dados(cfg: Config) -> DadosMercado:
    bruto = ler_arquivo_precos(cfg.caminho(cfg.dados.arquivo))
    precos = bruto[bruto.index >= pd.to_datetime(cfg.dados.data_inicio)]
    if precos.empty:
        raise ValueError(f"nenhum dado a partir de {cfg.dados.data_inicio}")

    benchmarks_existentes = [b for b in cfg.dados.benchmarks if b in precos.columns]
    faltando = sorted(set(cfg.dados.benchmarks) - set(benchmarks_existentes))
    if faltando:
        log.warning("benchmarks ausentes no arquivo (features correspondentes serão omitidas): %s", faltando)

    fora = set(cfg.colunas_fora_do_universo)
    universo = [c for c in precos.columns if c not in fora and not precos[c].isna().all()]
    if not universo:
        raise ValueError("nenhum ativo negociável encontrado depois de excluir benchmarks e não negociáveis")

    log.info("dados: %d datas (%s a %s), %d ativos, %d benchmarks",
             len(precos), precos.index.min().date(), precos.index.max().date(),
             len(universo), len(benchmarks_existentes))
    return DadosMercado(precos=precos, benchmarks=precos[benchmarks_existentes].copy(), universo=universo)
