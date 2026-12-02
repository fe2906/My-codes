"""Risco de mercado em Python: espelho independente do núcleo R (R/risco_mercado.R).

Serve para duas coisas: validar o núcleo R (teste de paridade, métrica a métrica) e
rodar o pipeline em máquinas sem R. As fórmulas e os nomes das métricas são os mesmos.

Convenções: X é T x n (linhas em ordem cronológica), w são exposições em fração do PL
(short negativo) e toda medida de perda é positiva.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm

from .config import MercadoCfg
from .rotulos import nome_cenario, rotulo_confianca


def janela_final(X: pd.DataFrame, n: int) -> pd.DataFrame:
    return X.iloc[-min(int(n), len(X)):]


def serie_carteira(X: pd.DataFrame, w: pd.Series) -> pd.Series:
    """r_p,t = sum_i w_i r_i,t."""
    return X[w.index] @ w


def fator_gaussiano(conf: float, medida: str = "var") -> float:
    z = norm.ppf(conf)
    return float(z) if medida == "var" else float(norm.pdf(z) / (1 - conf))


def decompor_risco(S: np.ndarray, w: np.ndarray, fator: float = 1.0) -> dict:
    """Euler: medida = fator * sqrt(w'Sw); contrib_i = fator * w_i (Sw)_i / sigma; soma = medida."""
    w = np.asarray(w, dtype=float)
    Sw = S @ w
    sig = float(np.sqrt(w @ Sw))
    if not np.isfinite(sig) or sig < 1e-14:
        return {"total": 0.0, "vol": 0.0, "contrib": np.zeros_like(w), "pct": np.full_like(w, np.nan)}
    contrib = fator * w * Sw / sig
    return {"total": fator * sig, "vol": sig, "contrib": contrib, "pct": contrib / (fator * sig)}


def risco_gaussiano(X: pd.DataFrame, w: pd.Series, conf: float, medida: str = "var") -> dict:
    S = np.atleast_2d(np.cov(X[w.index].to_numpy(), rowvar=False, ddof=1))
    return decompor_risco(S, w.to_numpy(), fator_gaussiano(conf, medida))


def pesos_ewma(n: int, lam: float, normalizar: bool = True) -> np.ndarray:
    """(1 - lambda) lambda^(T - t): o retorno mais recente pesa mais."""
    p = (1 - lam) * lam ** np.arange(n - 1, -1, -1, dtype=float)
    return p / p.sum() if normalizar else p


def cov_ewma(X: np.ndarray, lam: float, normalizar: bool = True) -> np.ndarray:
    """Covariância EWMA com média zero (RiskMetrics): S = sum_t p_t r_t r_t'."""
    X = np.asarray(X, dtype=float)
    p = pesos_ewma(X.shape[0], lam, normalizar)
    Xp = X * np.sqrt(p)[:, None]
    return Xp.T @ Xp


def es_historico(r: np.ndarray, conf: float) -> dict:
    """q = quantil linear (= tipo 7 do R) de 1 - conf; ES = -média(r | r <= q)."""
    r = np.asarray(r, dtype=float)
    q = float(np.quantile(r, 1 - conf))
    cauda = r[r <= q]
    return {"var": -q, "es": float(-cauda.mean()) if cauda.size else np.nan, "n_cauda": int(cauda.size), "q": q}


def es_historico_componente(X: pd.DataFrame, w: pd.Series, conf: float) -> dict:
    """contrib_i = -w_i * média(r_i nos dias de cauda da carteira); soma = ES histórico."""
    Xa = X[w.index].to_numpy()
    rp = Xa @ w.to_numpy()
    h = es_historico(rp, conf)
    dias = rp <= h["q"]
    h["contrib"] = -w.to_numpy() * Xa[dias].mean(axis=0)
    return h


def pesos_ativos(w: pd.Series, benchmark: str) -> pd.Series:
    a = w.copy()
    a[benchmark] = a.get(benchmark, 0.0) - 1.0
    return a


def betas(X: pd.DataFrame, b: pd.Series) -> pd.Series:
    bb = b.to_numpy()
    vb = np.var(bb, ddof=1)
    return pd.Series([np.cov(X[c].to_numpy(), bb, ddof=1)[0, 1] / vb for c in X.columns], index=X.columns)


def metricas_mercado(R: pd.DataFrame, w: pd.Series, m: MercadoCfg) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    """(resumo, componentes, piores dias) com os mesmos nomes do núcleo R."""
    conf, rc, dias_ano = m.confianca_var, rotulo_confianca(m.confianca_var), m.dias_ano
    X = janela_final(R, m.janela_vol)
    ativos = list(w.index)
    res: dict[str, float] = {}
    comp = pd.DataFrame({"ativo": ativos, "exposicao": w.to_numpy()})

    v = risco_gaussiano(X, w, conf, "var")
    res["vol_diaria"] = v["vol"]
    res["vol_anual"] = v["vol"] * np.sqrt(dias_ano)
    res[f"var_param_{rc}"] = v["total"]
    comp["var_contrib"] = v["contrib"]
    comp["var_pct"] = v["pct"]
    comp["vol_contrib_anual"] = v["contrib"] / fator_gaussiano(conf, "var") * np.sqrt(dias_ano)

    a = pesos_ativos(w, m.benchmark_te)
    S_a = np.atleast_2d(np.cov(X[a.index].to_numpy(), rowvar=False, ddof=1))
    te = decompor_risco(S_a, a.to_numpy(), np.sqrt(dias_ano))
    res[f"te_anual_{m.benchmark_te}"] = te["total"]
    comp["te_contrib_anual"] = pd.Series(te["contrib"], index=a.index)[ativos].to_numpy()

    Xe = janela_final(R, m.ewma_janela)
    e = decompor_risco(cov_ewma(Xe[ativos].to_numpy(), m.ewma_lambda, m.ewma_normalizar), w.to_numpy(),
                       fator_gaussiano(conf, "var"))
    res["vol_ewma_diaria"] = e["vol"]
    res["vol_ewma_anual"] = e["vol"] * np.sqrt(dias_ano)
    res[f"var_ewma_{rc}"] = e["total"]
    comp["var_ewma_contrib"] = e["contrib"]
    comp["var_ewma_pct"] = e["pct"]

    for nome, jan, cf in m.cenarios:
        Xk = janela_final(R, jan)
        g = risco_gaussiano(Xk, w, cf, "es")
        h = es_historico_componente(Xk, w, cf)
        rp = serie_carteira(Xk, w).to_numpy()
        res[f"es_gauss_{nome}"] = g["total"]
        res[f"es_hist_{nome}"] = h["es"]
        res[f"var_hist_{nome}"] = h["var"]
        res[f"n_cauda_{nome}"] = h["n_cauda"]
        res[f"excedencias_{nome}"] = int((rp <= -g["total"]).sum())
        comp[f"es_gauss_contrib_{nome}"] = g["contrib"]
        comp[f"es_hist_contrib_{nome}"] = h["contrib"]

    rp_v = serie_carteira(X, w)
    for b in m.benchmarks:
        bt = betas(X[ativos], X[b])
        res[f"beta_{b}"] = float((w * bt).sum())
        comp[f"beta_{b}"] = bt.to_numpy()
        comp[f"beta_pond_{b}"] = (w * bt).to_numpy()
    comp["correl_carteira"] = [np.corrcoef(X[c], rp_v)[0, 1] for c in ativos]
    comp["vol_anual_ativo"] = X[ativos].std(ddof=1).to_numpy() * np.sqrt(dias_ano)

    Xp = janela_final(R, m.piores_dias_janela)
    rp_p = serie_carteira(Xp, w)
    ordem = np.argsort(rp_p.to_numpy(), kind="stable")[: m.piores_dias_n]
    piores = pd.DataFrame({"posicao": np.arange(1, len(ordem) + 1),
                           "data": rp_p.index[ordem].strftime("%Y-%m-%d"),
                           "retorno_carteira": rp_p.to_numpy()[ordem]})
    for b in m.benchmarks:
        piores[b] = Xp[b].to_numpy()[ordem]
    return res, comp, piores


def calcular(R: pd.DataFrame, carteira: pd.DataFrame, m: MercadoCfg) -> dict[str, pd.DataFrame]:
    """Roda todas as carteiras da config. R já deve estar preparado (sem NaN)."""
    from .dados import pesos_carteira

    resumo, comps, piores = [], [], []
    for nome in m.carteiras:
        w = pesos_carteira(carteira, nome)
        res, comp, pi = metricas_mercado(R, w, m)
        resumo.append(pd.DataFrame({"carteira": nome, "metrica": list(res), "valor": list(res.values())}))
        comps.append(comp.assign(carteira=nome)[["carteira", *comp.columns]])
        piores.append(pi.assign(carteira=nome)[["carteira", *pi.columns]])
    return {"risco_resumo": pd.concat(resumo, ignore_index=True),
            "risco_componentes": pd.concat(comps, ignore_index=True),
            "piores_dias": pd.concat(piores, ignore_index=True)}


def cenarios_nomes(m: MercadoCfg) -> list[str]:
    return [nome_cenario(j, c, m.dias_ano) for j, c in zip(m.es_janelas, m.es_confiancas)]
