"""Extensões de cauda: ES por t-Student e por EVT (GPD) e contribuição de cauda por ativo.

O ES gaussiano do núcleo subestima perdas extremas quando a distribuição tem caudas
pesadas. Aqui o ES de cada cenário (janela x confiança) é estimado de quatro formas,
lado a lado, sobre a série de retorno da carteira atual:

- Gaussiano:  ES = sigma * phi(z_p) / (1 - p)                      (média zero, como no núcleo)
- Histórico:  ES = -média(r | r <= q_{1-p})
- t-Student:  MLE de (nu, mu, s);  ES = -mu + s * f_nu(t_{1-p}) / (1-p) * (nu + t_{1-p}^2) / (nu - 1)
- EVT (POT):  GPD(xi, beta) nos excessos das perdas acima de u;
              VaR_p = u + beta/xi * [ (n/N_u (1-p))^(-xi) - 1 ];  ES_p = VaR_p/(1-xi) + (beta - xi u)/(1-xi)
"""
from __future__ import annotations

import logging
import warnings

import numpy as np
import pandas as pd
from scipy.stats import genpareto, norm
from scipy.stats import t as student_t

from .config import CaudaCfg, MercadoCfg
from .dados import pesos_carteira
from .mercado import es_historico, es_historico_componente, janela_final, risco_gaussiano, serie_carteira

log = logging.getLogger(__name__)


def es_gaussiano(r: np.ndarray, conf: float) -> float:
    return float(np.std(r, ddof=1) * norm.pdf(norm.ppf(conf)) / (1 - conf))


def es_t_student(r: np.ndarray, conf: float) -> tuple[float, float]:
    """(ES, graus de liberdade). NaN se o ajuste falhar ou nu <= 1 (média infinita)."""
    r = np.asarray(r, dtype=float)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            nu, mu, s = student_t.fit(r)
    except Exception as exc:  # pragma: no cover - ajuste numérico raro de falhar
        log.warning("ajuste t-Student falhou: %s", exc)
        return np.nan, np.nan
    if not np.isfinite(nu) or nu <= 1:
        return np.nan, float(nu)
    q = student_t.ppf(1 - conf, nu)                     # quantil da t padrão (negativo)
    es_padrao = student_t.pdf(q, nu) / (1 - conf) * (nu + q**2) / (nu - 1)
    return float(-mu + s * es_padrao), float(nu)


def es_evt_gpd(r: np.ndarray, conf: float, quantil_limiar: float = 0.90,
               min_excedentes: int = 50) -> tuple[float, float, float]:
    """(ES, xi, beta) por Peaks-Over-Threshold. NaN quando:
    - há menos de `min_excedentes` excessos acima do limiar;
    - o quantil pedido não está além do limiar ((1-p) >= N_u/n): aí o histórico basta;
    - xi >= 1 (ES infinito)."""
    perdas = -np.asarray(r, dtype=float)
    n = perdas.size
    u = float(np.quantile(perdas, quantil_limiar))
    exc = perdas[perdas > u] - u
    n_u = exc.size
    if n_u < min_excedentes or (1 - conf) >= n_u / n:
        return np.nan, np.nan, np.nan
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            xi, _, beta = genpareto.fit(exc, floc=0)
    except Exception as exc_:  # pragma: no cover
        log.warning("ajuste GPD falhou: %s", exc_)
        return np.nan, np.nan, np.nan
    if not np.isfinite(xi) or xi >= 1:
        return np.nan, float(xi), float(beta)
    razao = n / n_u * (1 - conf)
    var_p = u + beta / xi * (razao ** (-xi) - 1) if abs(xi) > 1e-8 else u - beta * np.log(razao)
    return float(var_p / (1 - xi) + (beta - xi * u) / (1 - xi)), float(xi), float(beta)


def comparar_metodos(R: pd.DataFrame, carteira: pd.DataFrame, m: MercadoCfg, c: CaudaCfg) -> pd.DataFrame:
    """Uma linha por carteira x cenário, com o ES de cada método e os diagnósticos."""
    linhas = []
    for nome in c.carteiras:
        w = pesos_carteira(carteira, nome)
        for cen, jan, conf in m.cenarios:
            rp = serie_carteira(janela_final(R, jan), w).to_numpy()
            g = es_gaussiano(rp, conf)
            h = es_historico(rp, conf)
            et, nu = es_t_student(rp, conf)
            ee, xi, beta = es_evt_gpd(rp, conf, c.evt_quantil_limiar, c.evt_min_excedentes)
            linhas.append({
                "carteira": nome, "cenario": cen, "janela": jan, "confianca": conf, "n_obs": rp.size,
                "n_cauda": h["n_cauda"], "n_cauda_esperado": rp.size * (1 - conf),
                "es_gaussiano": g, "es_historico": h["es"], "es_t_student": et, "t_graus_liberdade": nu,
                "es_evt_gpd": ee, "evt_xi": xi, "evt_beta": beta,
                "razao_hist_gauss": h["es"] / g if g else np.nan,
                "razao_evt_gauss": ee / g if g and np.isfinite(ee) else np.nan,
                "historico_confiavel": h["n_cauda"] >= c.min_obs_cauda,
            })
    return pd.DataFrame(linhas)


def contribuicao_cauda(R: pd.DataFrame, carteira: pd.DataFrame, m: MercadoCfg, c: CaudaCfg) -> pd.DataFrame:
    """ES histórico por componente vs ES gaussiano por componente, só nos cenários com cauda
    suficiente (n_cauda >= min_obs_cauda). Mostra quem perde nos dias ruins de verdade."""
    linhas = []
    for nome in c.carteiras:
        w = pesos_carteira(carteira, nome)
        for cen, jan, conf in m.cenarios:
            Xk = janela_final(R, jan)
            h = es_historico_componente(Xk, w, conf)
            if h["n_cauda"] < c.min_obs_cauda:
                continue
            g = risco_gaussiano(Xk, w, conf, "es")
            for i, ativo in enumerate(w.index):
                linhas.append({
                    "carteira": nome, "cenario": cen, "ativo": ativo, "exposicao": w.iloc[i],
                    "n_cauda": h["n_cauda"], "es_hist_carteira": h["es"], "es_hist_contrib": h["contrib"][i],
                    "es_hist_pct": h["contrib"][i] / h["es"], "es_gauss_carteira": g["total"],
                    "es_gauss_contrib": g["contrib"][i], "es_gauss_pct": g["pct"][i],
                })
    return pd.DataFrame(linhas)
