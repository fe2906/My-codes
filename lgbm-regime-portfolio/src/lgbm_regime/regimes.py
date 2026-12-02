"""Regimes de mercado (bull/bear) por Markov switching e busca do último período do mesmo regime."""
from __future__ import annotations

import logging
import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.tools.sm_exceptions import ValueWarning

log = logging.getLogger(__name__)

BEAR, BULL = 0, 1


def suavizar_regimes(regimes: pd.Series, min_periodos: int) -> pd.Series:
    """Funde blocos com menos de `min_periodos` observações ao bloco anterior."""
    regimes = regimes.sort_index()
    blocos: list[tuple[int, pd.Timestamp, pd.Timestamp]] = []
    atual, inicio = regimes.iloc[0], regimes.index[0]
    for data, reg in regimes.items():
        if reg != atual:
            blocos.append((atual, inicio, data))
            atual, inicio = reg, data
    blocos.append((atual, inicio, regimes.index[-1]))

    corrigidos: list[tuple[int, pd.Timestamp, pd.Timestamp]] = []
    for i, (reg, ini, fim) in enumerate(blocos):
        if len(regimes.loc[ini:fim]) < min_periodos and i > 0:
            reg_ant, ini_ant, _ = corrigidos[-1]
            corrigidos[-1] = (reg_ant, ini_ant, fim)
        else:
            corrigidos.append((reg, ini, fim))

    suave = pd.Series(np.nan, index=regimes.index, dtype=float)
    for reg, ini, fim in corrigidos:      # limites inclusivos: o bloco seguinte sobrescreve a data de fronteira
        suave.loc[ini:fim] = reg
    return suave.ffill().astype(int)


def identificar_regimes_markov(retornos: pd.Series, k_regimes: int = 2, min_periodos: int = 6) -> pd.Series | None:
    """Ajusta um MarkovRegression com média e variância por regime.

    Devolve 1 (bull, regime de maior média) ou 0 (bear) por data, suavizado; None se não convergir.
    """
    validos = retornos.dropna()
    if len(validos) < 50:
        log.warning("Markov: dados insuficientes (%d observações)", len(validos))
        return None
    try:
        with warnings.catch_warnings():   # índice sem frequência declarada: irrelevante aqui (não há previsão)
            warnings.simplefilter("ignore", category=ValueWarning)
            resultado = sm.tsa.MarkovRegression(validos, k_regimes=k_regimes, trend="c",
                                                switching_variance=True).fit(disp=False)
    except Exception as e:  # LinAlgError, não convergência etc.: sem regime, o backtest usa o fallback
        log.error("Markov: falha no ajuste: %s", e)
        return None

    bull = 1 if resultado.params["const[1]"] > resultado.params["const[0]"] else 0
    probs = resultado.smoothed_marginal_probabilities
    col_bull, col_bear = f"smoothed_marginal_probability_{bull}", f"smoothed_marginal_probability_{1 - bull}"
    if col_bull in probs.columns and col_bear in probs.columns:
        regimes = (probs[col_bull] > probs[col_bear]).astype(int)
    else:  # statsmodels pode nomear as colunas só pelo número do regime
        regimes = (probs.idxmax(axis=1).astype(str).str.extract(r"(\d+)$")[0].astype(int) == bull).astype(int)
    regimes.name = "regime"
    return suavizar_regimes(regimes, min_periodos)


def encontrar_periodo_regime_anterior(regimes: pd.Series | None, data_alvo: pd.Timestamp, regime_alvo: int,
                                      min_anos: float, observacoes_por_ano: float
                                      ) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """Último bloco contínuo de `regime_alvo` antes de `data_alvo` com pelo menos `min_anos`.

    `observacoes_por_ano` converte anos em observações da série de regimes
    (o original usava 20, mas a série é de 5 em 5 dias úteis: ~50 por ano).
    """
    if regimes is None or regimes.empty:
        return None
    antes = regimes[regimes.index < data_alvo]
    if antes.empty:
        return None
    fim = inicio = None
    for data, reg in zip(antes.index[::-1], antes.values[::-1]):
        if reg == regime_alvo:
            if fim is None:
                fim = data
            inicio = data
        elif fim is not None:
            break
    if inicio is None:
        return None
    if len(antes.loc[inicio:fim]) >= int(min_anos * observacoes_por_ano):
        log.info("período do regime %d: %s a %s", regime_alvo, inicio.date(), fim.date())
        return inicio, fim
    return None
