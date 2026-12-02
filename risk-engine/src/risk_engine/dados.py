"""Leitura das entradas (CSV) e preparação dos retornos.

Formatos (todos com separador vírgula, ponto decimal e datas ISO):
- retornos.csv:        data, <série 1>, <série 2>, ...  (retorno diário simples; vazio = sem histórico)
- carteira.csv:        carteira, ativo, classe, setor, preco, quantidade, notional, exposicao,
                       adv_30d, free_float, short_interest
- nav.csv:             data, carteira, cota, pl
- exposicoes_hist.csv: data, carteira, long_acoes, short_acoes, net_<grupo de netting>...
- movimentacoes.csv:   data, fundo, cotista, tipo (APLICACAO | RESGATE), cotas, valor
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .config import Config

log = logging.getLogger(__name__)

MIN_OBS_PROXY = 20  # mínimo de dias em comum para estimar o beta do proxy (igual no R)


def ler_retornos(cfg: Config) -> pd.DataFrame:
    df = pd.read_csv(cfg.entrada(cfg.dados.retornos), parse_dates=["data"])
    if df["data"].duplicated().any():
        raise ValueError(f"datas repetidas em {cfg.dados.retornos}: {df.loc[df['data'].duplicated(), 'data'].iloc[0]}")
    return df.sort_values("data").set_index("data").astype(float)


def ler_carteira(cfg: Config) -> pd.DataFrame:
    df = pd.read_csv(cfg.entrada(cfg.dados.carteira))
    obrig = {"carteira", "ativo", "classe", "preco", "quantidade", "notional", "exposicao",
             "adv_30d", "free_float", "short_interest"}
    faltam = obrig - set(df.columns)
    if faltam:
        raise ValueError(f"colunas ausentes em {cfg.dados.carteira}: {sorted(faltam)}")
    return df


def ler_nav(cfg: Config) -> pd.DataFrame:
    return pd.read_csv(cfg.entrada(cfg.dados.nav), parse_dates=["data"]).sort_values(["carteira", "data"])


def ler_exposicoes(cfg: Config) -> pd.DataFrame:
    return pd.read_csv(cfg.entrada(cfg.dados.exposicoes), parse_dates=["data"]).sort_values(["carteira", "data"])


def ler_movimentacoes(cfg: Config) -> pd.DataFrame:
    return pd.read_csv(cfg.entrada(cfg.dados.movimentacoes), parse_dates=["data"])


def conferir_series(ret: pd.DataFrame, carteira: pd.DataFrame, carteiras: list[str]) -> None:
    """Toda série de risco usada nas carteiras precisa existir na tabela de retornos."""
    usadas = set(carteira.loc[carteira["carteira"].isin(carteiras), "ativo"])
    faltam = sorted(usadas - set(ret.columns))
    if faltam:
        raise ValueError(f"séries sem histórico de retorno cadastrado: {faltam}")


def preparar_retornos(ret: pd.DataFrame, politica: str, serie_proxy: str | None = None) -> pd.DataFrame:
    """Trata retornos ausentes (ativo sem histórico, como um IPO recente).

    - zero:       ausente vira 0. Nas janelas longas a carteira
                  "não oscila" nesses dias e o ES fica subestimado.
    - proxy_beta: ausente vira beta x retorno do benchmark, com o beta estimado nos dias
                  em que os dois existem (mínimo de 20; abaixo disso usa beta 1).
    """
    out = ret.copy()
    if politica == "zero":
        return out.fillna(0.0)
    if politica != "proxy_beta":
        raise ValueError(f"política de faltantes desconhecida: {politica}")
    if serie_proxy not in out.columns:
        raise ValueError(f"série proxy '{serie_proxy}' não está nos retornos")
    b = out[serie_proxy]
    for col in out.columns[out.isna().any()]:
        if col == serie_proxy:
            continue
        x = out[col]
        ok = x.notna() & b.notna()
        if ok.sum() >= MIN_OBS_PROXY:
            xb, bb = x[ok].to_numpy(), b[ok].to_numpy()
            beta = np.cov(xb, bb, ddof=1)[0, 1] / np.var(bb, ddof=1)
        else:
            beta = 1.0
            log.warning("série %s: só %d dias em comum com %s; proxy com beta 1", col, ok.sum(), serie_proxy)
        falt = x.isna()
        out.loc[falt, col] = beta * b[falt]
        log.info("série %s: %d retornos ausentes preenchidos por proxy (beta %.3f vs %s)",
                 col, int(falt.sum()), beta, serie_proxy)
    return out.fillna(0.0)


def pesos_carteira(carteira: pd.DataFrame, nome: str) -> pd.Series:
    """Exposição (fração do PL) por ativo, somando linhas repetidas do mesmo ativo."""
    c = carteira[carteira["carteira"] == nome]
    if c.empty:
        raise ValueError(f"carteira '{nome}' não encontrada")
    return c.groupby("ativo")["exposicao"].sum().sort_index()


def pl_atual(nav: pd.DataFrame) -> dict[str, float]:
    """PL na última data disponível de cada fundo."""
    ult = nav.sort_values("data").groupby("carteira").tail(1)
    return dict(zip(ult["carteira"], ult["pl"].astype(float)))
