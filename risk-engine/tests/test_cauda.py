from __future__ import annotations

import numpy as np
from scipy import integrate
from scipy.stats import genpareto
from scipy.stats import t as student_t

from risk_engine import cauda


def test_es_t_student_bate_com_a_integral():
    """ES da t ajustada = -E[X | X <= q], conferido por integração numérica."""
    r = student_t.rvs(4, loc=0.0005, scale=0.01, size=20000, random_state=5)
    es, nu = cauda.es_t_student(r, 0.99)
    nu_, mu, s = student_t.fit(r)
    q = student_t.ppf(0.01, nu_, mu, s)
    integral, _ = integrate.quad(lambda x: x * student_t.pdf(x, nu_, mu, s), -np.inf, q)
    assert np.isclose(es, -integral / 0.01, rtol=1e-4)
    assert 3 < nu < 5.5


def test_evt_recupera_es_de_pareto_generalizada():
    """Perdas exatamente GPD acima de u=0: o ES estimado deve ficar perto do teórico."""
    xi, beta = 0.25, 0.01
    perdas = genpareto.rvs(xi, scale=beta, size=40000, random_state=11)
    conf = 0.999
    es, xi_hat, _ = cauda.es_evt_gpd(-perdas, conf, quantil_limiar=0.90, min_excedentes=50)
    var_teo = genpareto.ppf(conf, xi, scale=beta)
    es_teo = var_teo / (1 - xi) + beta / (1 - xi)
    assert abs(xi_hat - xi) < 0.06
    assert np.isclose(es, es_teo, rtol=0.15)


def test_evt_recusa_quando_nao_ha_extrapolacao():
    r = np.random.default_rng(1).standard_normal(500) * 0.01
    # quantil pedido (15% de cauda) não está além do limiar (10% de excessos): o histórico basta
    es, xi, _ = cauda.es_evt_gpd(r, 0.85, quantil_limiar=0.90, min_excedentes=20)
    assert np.isnan(es) and np.isnan(xi)
    # poucos excessos (50 < 60)
    es, xi, _ = cauda.es_evt_gpd(r, 0.99, quantil_limiar=0.90, min_excedentes=60)
    assert np.isnan(es)


def test_comparativo_e_contribuicao(cfg, retornos, sinteticos):
    comp = cauda.comparar_metodos(retornos, sinteticos["carteira"], cfg.mercado, cfg.cauda)
    assert len(comp) == len(cfg.cauda.carteiras) * len(cfg.mercado.cenarios)
    assert (comp["es_gaussiano"] > 0).all() and (comp["es_t_student"] > 0).all()
    assert (~comp.loc[comp["n_cauda"] < cfg.cauda.min_obs_cauda, "historico_confiavel"]).all()
    contrib = cauda.contribuicao_cauda(retornos, sinteticos["carteira"], cfg.mercado, cfg.cauda)
    soma = contrib.groupby(["carteira", "cenario"]).agg(s=("es_hist_contrib", "sum"), es=("es_hist_carteira", "first"))
    np.testing.assert_allclose(soma["s"], soma["es"])
    assert (contrib["n_cauda"] >= cfg.cauda.min_obs_cauda).all()
