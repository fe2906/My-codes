"""Métricas de performance e de qualidade das previsões.

Os retornos da carteira são por período de rebalanceamento (`horizonte` dias úteis), então a
anualização usa 252 / horizonte períodos por ano. O script original usava √252 sobre retornos de
5 dias, o que superestimava o Sharpe e a volatilidade em ~2,2x (√5).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score


def periodos_por_ano(horizonte: int) -> float:
    return 252 / horizonte


def retorno_cdi_por_periodo(carteira: pd.DataFrame, cdi: pd.Series | None) -> pd.Series | None:
    """Retorno do CDI (índice acumulado) entre data_rebalance e data_fim de cada período."""
    if cdi is None or cdi.dropna().empty:
        return None
    cdi = cdi.dropna()
    valores = [cdi.asof(fim) / cdi.asof(ini) - 1 for ini, fim in zip(carteira["data_rebalance"], carteira.index)]
    return pd.Series(valores, index=carteira.index)


def calcular_metricas(retornos: pd.Series, horizonte: int, rf: pd.Series | None = None) -> dict[str, float]:
    """CAGR, vol, Sharpe (sobre zero e sobre o CDI), drawdown máximo, VaR/ES 95% por período e % de períodos positivos."""
    r = retornos.dropna()
    if r.empty or r.std() == 0:
        return {}
    ppy = periodos_por_ano(horizonte)
    acumulado = (1 + r).cumprod()
    drawdown = acumulado / acumulado.cummax() - 1
    var95 = np.percentile(r, 5)
    m = {
        "Retorno anualizado (CAGR)": acumulado.iloc[-1] ** (ppy / len(r)) - 1,
        "Volatilidade anual": r.std() * np.sqrt(ppy),
        "Sharpe (sobre zero)": r.mean() / r.std() * np.sqrt(ppy),
        "Drawdown máximo": drawdown.min(),
        f"VaR 95% ({horizonte} dias)": var95,
        f"ES 95% ({horizonte} dias)": r[r <= var95].mean(),
        "Períodos positivos": (r > 0).mean(),
        "Períodos": float(len(r)),
    }
    if rf is not None:
        excesso = (r - rf.reindex(r.index)).dropna()
        if len(excesso) > 1 and excesso.std() > 0:
            m["Sharpe (sobre o CDI)"] = excesso.mean() / excesso.std() * np.sqrt(ppy)
            m["CDI anualizado no período"] = (1 + rf.reindex(r.index).dropna()).prod() ** (ppy / len(r)) - 1
    return m


def metricas_rolling(retornos: pd.Series, benchmark: pd.Series, janela: int, horizonte: int) -> pd.DataFrame:
    """Sharpe, vol, drawdown e beta móveis (janela em períodos de rebalanceamento)."""
    df = pd.DataFrame({"r": retornos, "b": benchmark}).dropna()
    if len(df) < janela:
        return pd.DataFrame()
    ppy = periodos_por_ano(horizonte)
    media, desvio = df["r"].rolling(janela).mean(), df["r"].rolling(janela).std()
    acumulado = (1 + df["r"]).cumprod()
    out = pd.DataFrame(index=df.index)
    out["sharpe"] = media / desvio.replace(0, np.nan) * np.sqrt(ppy)
    out["vol"] = desvio * np.sqrt(ppy)
    out["drawdown_max"] = (acumulado / acumulado.cummax() - 1).rolling(janela).min()
    out["beta"] = df["r"].rolling(janela).cov(df["b"]) / df["b"].rolling(janela).var().replace(0, np.nan)
    return out.dropna()


def retorno_benchmark_por_periodo(carteira: pd.DataFrame, serie: pd.Series) -> pd.Series:
    """Retorno do benchmark nos mesmos períodos da carteira (para beta e comparação)."""
    s = serie.dropna()
    return pd.Series([s.asof(f) / s.asof(i) - 1 for i, f in zip(carteira["data_rebalance"], carteira.index)],
                     index=carteira.index)


def taxa_acerto_carteira(carteira: pd.DataFrame, posicoes: pd.DataFrame) -> pd.DataFrame:
    """Em cada período com posição: a carteira subiu? (todas as escolhidas têm P(alta) > limiar,
    então a "previsão" da carteira é sempre alta; o original chamava isso de acurácia direcional)."""
    investidos = posicoes["data_rebalance"].unique()
    c = carteira[carteira["data_rebalance"].isin(investidos)].copy()
    c["acertou"] = (c["retorno"] > 0).astype(int)
    return c[["data_rebalance", "retorno", "acertou"]]


def avaliar_previsoes(probs: pd.DataFrame, precos: pd.DataFrame, horizonte: int, retorno_alvo: float,
                      prob_minima: float) -> dict[str, float]:
    """Qualidade do classificador em todas as previsões (ativo x data), contra o rótulo realizado.

    A previsão de `data_rebalance` usa dados até o pregão anterior (`data_previsao`); o rótulo real é o
    retorno de `data_previsao` até `horizonte` pregões depois - a mesma definição usada no treino.
    """
    if probs.empty:
        return {}
    futuro = precos.shift(-horizonte) / precos - 1
    longo = futuro.stack().rename("retorno_futuro").reset_index()
    longo.columns = ["data_previsao", "ticker", "retorno_futuro"]
    posicao = precos.index.get_indexer(pd.DatetimeIndex(probs["data_rebalance"])) - 1
    probs = probs.assign(data_previsao=precos.index[np.clip(posicao, 0, None)])[posicao >= 0]
    df = probs.merge(longo, on=["data_previsao", "ticker"], how="inner").dropna()
    if df.empty or df["retorno_futuro"].gt(retorno_alvo).nunique() < 2:
        return {}
    real = (df["retorno_futuro"] > retorno_alvo).astype(int)
    prev = (df["probabilidade"] > 0.5).astype(int)
    escolhidos = df["probabilidade"] > prob_minima
    return {
        "Previsões avaliadas": float(len(df)),
        "AUC": roc_auc_score(real, df["probabilidade"]),
        "Acurácia (corte 0,5)": (prev == real).mean(),
        "Taxa-base de alta": real.mean(),
        f"Precisão acima de {prob_minima:.0%}": real[escolhidos].mean() if escolhidos.any() else np.nan,
    }
