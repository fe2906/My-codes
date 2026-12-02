"""Construção da carteira: seleção por probabilidade, filtro de correlação e pesos."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import CarteiraCfg, FiltroCorrelacaoCfg
from .features import variacao_pct


def selecionar_por_probabilidade(probs: pd.Series, prob_minima: float, max_ativos: int) -> list[str]:
    """Ativos acima de `prob_minima`, do mais provável para o menos, no máximo `max_ativos`."""
    candidatos = probs[probs > prob_minima]
    if len(candidatos) > max_ativos:
        return list(candidatos.nlargest(max_ativos).index)
    return list(candidatos.sort_values(ascending=False).index)


def limiar_correlacao_dinamico(serie_regime: pd.Series, cfg: FiltroCorrelacaoCfg) -> float:
    """Correlação média máxima aceita, conforme a vol recente do benchmark vs o seu histórico.

    Vol alta -> exige carteira mais descorrelacionada; vol baixa -> tolera mais correlação.
    """
    retornos = variacao_pct(serie_regime)
    vol_hist = retornos.rolling(cfg.vol_historico_dias, min_periods=cfg.vol_historico_dias // 2).std() * np.sqrt(252)
    vol_recente = retornos.tail(cfg.vol_lookback_dias).std() * np.sqrt(252)
    if pd.isna(vol_recente) or vol_hist.dropna().empty:
        return cfg.limiar_vol_media
    if vol_recente > vol_hist.quantile(cfg.quantil_vol_alta):
        return cfg.limiar_vol_alta
    if vol_recente < vol_hist.quantile(cfg.quantil_vol_baixa):
        return cfg.limiar_vol_baixa
    return cfg.limiar_vol_media


def filtrar_por_correlacao(precos: pd.DataFrame, ativos: list[str], data: pd.Timestamp,
                           limiar: float, cfg: FiltroCorrelacaoCfg) -> list[str]:
    """Remove, um a um, o ativo mais correlacionado com os demais até a correlação média
    (em módulo) ficar abaixo do `limiar` ou restarem `min_ativos`."""
    if len(ativos) <= 1:
        return list(ativos)
    restantes = list(ativos)
    inicio = data - pd.Timedelta(days=cfg.lookback_dias * 1.5)   # dias corridos ~ lookback em dias úteis
    while len(restantes) > cfg.min_ativos:
        retornos = variacao_pct(precos.loc[inicio:data, restantes]).dropna()
        if len(retornos) < 10 or len(restantes) < 2:
            break
        corr = retornos.corr()
        triangulo = corr.where(np.triu(np.ones(corr.shape), k=1).astype(bool))
        if triangulo.stack().abs().mean() <= limiar:
            break
        media_por_ativo = (corr.abs().sum(axis=1) - 1) / (len(restantes) - 1)
        restantes.remove(media_por_ativo.idxmax())
    return restantes


def calcular_pesos(ativos: list[str], peso_maximo: float) -> pd.Series:
    """Peso igual limitado a `peso_maximo`; o que não for alocado fica em caixa."""
    if not ativos:
        return pd.Series(dtype=float)
    peso = 1.0 / len(ativos) if len(ativos) * peso_maximo > 1.0 else peso_maximo
    return pd.Series(peso, index=ativos)


def retorno_periodo(precos: pd.DataFrame, pesos: pd.Series, inicio: pd.Timestamp, fim: pd.Timestamp,
                    custo: float) -> tuple[pd.Series, float, float]:
    """Retornos por ativo entre `inicio` e `fim`, retorno bruto da carteira e líquido do custo."""
    ativos = list(pesos.index)
    p0 = precos.loc[inicio, ativos]
    p1 = precos.loc[fim, ativos]
    retornos = ((p1 / p0.replace(0, np.nan)) - 1).fillna(0)
    w, r = pesos.align(retornos, join="inner")
    bruto = float((r * w).sum())
    return retornos, bruto, bruto - custo


def montar_carteira(probs: pd.Series, precos: pd.DataFrame, serie_regime: pd.Series | None,
                    data_previsao: pd.Timestamp, prob_minima: float, aplicar_filtro: bool,
                    cfg: CarteiraCfg) -> list[str]:
    """Seleção completa: probabilidade -> (filtro de correlação com limiar dinâmico)."""
    ativos = selecionar_por_probabilidade(probs, prob_minima, cfg.max_ativos)
    if aplicar_filtro and cfg.filtro_correlacao.ativo and len(ativos) > 1:
        limiar = cfg.filtro_correlacao.limiar_vol_media
        if serie_regime is not None:
            limiar = limiar_correlacao_dinamico(serie_regime.loc[:data_previsao], cfg.filtro_correlacao)
        ativos = filtrar_por_correlacao(precos, ativos, data_previsao, limiar, cfg.filtro_correlacao)
    return ativos
