# -*- coding: utf-8 -*-
"""
Modelo de fatores -> score por horizonte (short / medium / long).

NAO e previsao de preco. Cada fator vira z-score winsorizado (robusto a outlier)
e o score do horizonte e a soma ponderada dos fatores (pesos em config.SCORING_WEIGHTS,
100% ajustaveis). Fatores ausentes (ex.: graded/pop sem tier pago) contam como 0
(neutro) - a carta nao e premiada nem punida por falta de dado.

Cada carta guarda o breakdown (subscores) dos fatores que mais contribuiram, para
o relatorio ser auditavel.
"""
from __future__ import annotations

import json
import logging

import numpy as np
import pandas as pd

from . import config

log = logging.getLogger("pokequant.scoring")

# Mapa fator -> (coluna de origem, sinal). Sinal -1 = "menos e melhor".
FACTOR_SOURCE = {
    "mom_1m": ("mom_1m", +1),
    "mom_3m": ("mom_3m", +1),
    "mom_6m": ("mom_6m", +1),
    "mom_12m": ("mom_12m", +1),
    "mom_24m": ("mom_24m", +1),
    "mom_full": ("mom_full", +1),      # retorno do periodo cheio (maior janela)
    "trend_slope": ("trend_slope", +1),
    "trend_r2": ("trend_r2", +1),
    "vol_penalty": ("vol", -1),
    "drawdown_penalty": ("drawdown", -1),
    "scarcity": ("scarcity", +1),
    "vintage": ("vintage_premium", +1),
    "rarity": ("rarity_tier", +1),
    "chase": ("chase", +1),
    "liquidity": ("liquidity", +1),
    "grade_premium": ("grade_premium", +1),
    "grade_spread": ("grade_spread", +1),
    "pop_scarcity": ("pop_scarcity", +1),
}


def _winsor_z(s: pd.Series) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce")
    valid = s.dropna()
    if valid.empty:
        return pd.Series(np.nan, index=s.index)
    lo, hi = valid.quantile(config.WINSOR_LIMITS)
    c = s.clip(lo, hi)
    mu, sd = c.mean(), c.std()
    if not sd or np.isnan(sd):
        return pd.Series(0.0, index=s.index)
    return (c - mu) / sd


def compute_scores(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()

    # Constroi z-score de cada fator usado em qualquer horizonte.
    used = set()
    for w in config.SCORING_WEIGHTS.values():
        used.update(w.keys())

    zcols = {}
    for factor in used:
        col, sign = FACTOR_SOURCE[factor]
        if col not in df.columns:
            zcols[factor] = pd.Series(np.nan, index=df.index)
            continue
        zcols[factor] = _winsor_z(df[col]) * sign
    z = pd.DataFrame(zcols, index=df.index)

    # Confianca de dados (0-1): profundidade da serie + presenca de graded/liq real.
    span = df.get("span_days", pd.Series(0, index=df.index)).fillna(0)
    nobs = df.get("n_obs", pd.Series(0, index=df.index)).fillna(0)
    conf = (0.5 * (span / 730).clip(0, 1) + 0.3 * (nobs / 24).clip(0, 1))
    conf = conf + 0.1 * df.get("liquidity_real", pd.Series(np.nan)).notna()
    conf = conf + 0.1 * df.get("grade_premium", pd.Series(np.nan)).notna()
    df["confidence"] = conf.clip(0, 1).round(2)

    # Score por horizonte + breakdown.
    for horizon, weights in config.SCORING_WEIGHTS.items():
        contrib = pd.DataFrame(index=df.index)
        for factor, w in weights.items():
            contrib[factor] = z[factor].fillna(0.0) * w
        df[f"score_{horizon}"] = contrib.sum(axis=1)
        df[f"rank_{horizon}"] = df[f"score_{horizon}"].rank(
            ascending=False, method="min").astype(int)

        # Guarda os 4 fatores de maior contribuicao (abs) por carta.
        def _top(row):
            r = row.reindex(weights.keys()).astype(float)
            top = r.reindex(r.abs().sort_values(ascending=False).index).head(4)
            return json.dumps({k: round(float(v), 2) for k, v in top.items()})
        df[f"subscores_{horizon}"] = contrib.apply(_top, axis=1)

    log.info("Scores calculados p/ %d cartas", len(df))
    return df


def top_n(df: pd.DataFrame, horizon: str, n: int,
          min_confidence: float = 0.0,
          require_liquidity: bool = False) -> pd.DataFrame:
    out = df.sort_values(f"score_{horizon}", ascending=False)
    if min_confidence:
        out = out[out["confidence"] >= min_confidence]
    if require_liquidity:
        out = out[out["liquidity"].fillna(0) > 0]
    return out.head(n)
