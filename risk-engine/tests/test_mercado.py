from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm

from risk_engine import mercado
from risk_engine.dados import pesos_carteira


def _dados(seed=3, n=400):
    rng = np.random.default_rng(seed)
    X = pd.DataFrame(rng.normal(0, 0.01, (n, 4)), columns=["A", "B", "C", "IDX"])
    X["A"] += 0.8 * X["IDX"]
    return X, pd.Series({"A": 0.5, "B": -0.2, "C": 0.3})


def test_euler_soma_e_formula_fechada():
    X, w = _dados()
    sig = (X[w.index] @ w).std(ddof=1)
    v = mercado.risco_gaussiano(X, w, 0.95, "var")
    e = mercado.risco_gaussiano(X, w, 0.99, "es")
    assert np.isclose(v["contrib"].sum(), v["total"]) and np.isclose(v["total"], norm.ppf(0.95) * sig)
    assert np.isclose(e["contrib"].sum(), e["total"]) and np.isclose(e["total"], sig * norm.pdf(norm.ppf(0.99)) / 0.01)


def test_ewma_pesos_e_covariancia():
    p = mercado.pesos_ewma(90, 0.94)
    assert np.isclose(p.sum(), 1) and p.argmax() == 89 and np.isclose(p[-2] / p[-1], 0.94)
    assert np.isclose(mercado.pesos_ewma(90, 0.94, normalizar=False).sum(), 1 - 0.94**90)
    X, _ = _dados()
    Xa = X.iloc[:90, :3].to_numpy()
    S = sum(p[t] * np.outer(Xa[t], Xa[t]) for t in range(90))
    np.testing.assert_allclose(mercado.cov_ewma(Xa, 0.94), S)


def test_es_historico():
    r = np.array([-0.05, -0.04, -0.03, -0.02, -0.01, 0, 0.01, 0.02, 0.03, 0.04])
    h = mercado.es_historico(r, 0.8)
    assert np.isclose(h["var"], 0.032) and np.isclose(h["es"], 0.045) and h["n_cauda"] == 2
    X, w = _dados()
    hc = mercado.es_historico_componente(X, w, 0.95)
    assert np.isclose(hc["contrib"].sum(), hc["es"])


def test_te_zero_para_o_proprio_benchmark_e_beta_linear():
    X, w = _dados()
    a = mercado.pesos_ativos(pd.Series({"IDX": 1.0}), "IDX")
    assert a["IDX"] == 0
    b = mercado.betas(X[w.index], X["IDX"])
    rp = X[w.index] @ w
    assert np.isclose((w * b).sum(), np.cov(rp, X["IDX"])[0, 1] / X["IDX"].var())


def test_metricas_nas_carteiras_sinteticas(cfg, retornos, sinteticos):
    res, comp, piores = mercado.metricas_mercado(retornos, pesos_carteira(sinteticos["carteira"], "FUNDO_A"), cfg.mercado)
    assert np.isclose(comp["var_contrib"].sum(), res["var_param_95"])
    for nome, _, _ in cfg.mercado.cenarios:
        assert np.isclose(comp[f"es_gauss_contrib_{nome}"].sum(), res[f"es_gauss_{nome}"])
        assert np.isclose(comp[f"es_hist_contrib_{nome}"].sum(), res[f"es_hist_{nome}"])
    assert len(piores) == cfg.mercado.piores_dias_n and piores["retorno_carteira"].is_monotonic_increasing
    # benchmark como carteira: TE zero e beta 1 contra si mesmo
    rb, _, _ = mercado.metricas_mercado(retornos, pd.Series({"IDX_AMPLO": 1.0}), cfg.mercado)
    assert rb["te_anual_IDX_AMPLO"] == 0 and np.isclose(rb["beta_IDX_AMPLO"], 1)
