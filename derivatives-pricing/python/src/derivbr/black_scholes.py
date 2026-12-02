"""Black-Scholes (com dividend yield) e Black-76 (opções sobre futuros), com gregas analíticas.

Os dois modelos são casos do Black-Scholes generalizado com custo de carregamento ``b``:

    d1 = [ln(S/K) + (b + σ²/2)·T] / (σ·√T)        d2 = d1 - σ·√T
    call = S·e^{(b-r)T}·N(d1) - K·e^{-rT}·N(d2)
    put  = K·e^{-rT}·N(-d2) - S·e^{(b-r)T}·N(-d1)

- Black-Scholes-Merton (ação/índice com dividend yield contínuo q): b = r - q.
- Black-76 (opção europeia sobre futuro, S = F): b = 0.

Convenções:
- Taxas contínuas ao ano e T em anos. No Brasil, com a taxa pré na base 252, use
  ``T = DU/252`` e ``r = ln(1 + taxa_252)``: assim ``e^{-rT} = (1 + taxa_252)^(-DU/252)`` exatamente
  (ver ``taxa_continua``).
- Gregas por unidade: vega por 1,00 de vol (divida por 100 para "por ponto de vol"), theta por ano
  (= -dV/dT; divida por 252 para theta por dia útil), rho por 1,00 de taxa contínua.
- ``tipo`` aceita "call"/"put", "c"/"p" e a notação da B3 "C" (compra) / "V" (venda = put).
- Tudo é vetorizado (broadcasting do numpy). Entradas escalares devolvem ``float``.
- No limite σ·√T = 0 (vencimento ou vol zero) o preço é o valor intrínseco descontado do forward.
"""
from __future__ import annotations

import numpy as np
from scipy.special import ndtr

_RAIZ_2PI = np.sqrt(2.0 * np.pi)


def taxa_continua(taxa_252):
    """Taxa exponencial base 252 (ex.: 0,1365 = 13,65% a.a.) para a taxa contínua equivalente."""
    return np.log1p(taxa_252)


def _pdf(x):
    return np.exp(-0.5 * x * x) / _RAIZ_2PI


def sinal_tipo(tipo) -> np.ndarray:
    """+1 para call e -1 para put, aceitando call/put, c/p e C/V (padrão B3)."""
    t = np.char.lower(np.char.strip(np.asarray(tipo, dtype=str)))
    call = np.isin(t, ("c", "call", "compra"))
    put = np.isin(t, ("p", "put", "v", "venda"))
    if not np.all(call | put):
        raise ValueError(f"tipo de opção inválido: {np.unique(t[~(call | put)])}")
    return np.where(call, 1.0, -1.0)


def _saida(x, escalar: bool):
    return float(x) if escalar else x


def _validar(S, K, T, sigma) -> None:
    if np.any(S <= 0) or np.any(K <= 0):
        raise ValueError("preço do ativo e strike precisam ser positivos")
    if np.any(T < 0) or np.any(sigma < 0):
        raise ValueError("prazo e volatilidade não podem ser negativos")


def _d1_d2(S, K, T, b, sigma):
    vol_t = sigma * np.sqrt(T)
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(S / K) + (b + 0.5 * sigma * sigma) * T) / vol_t
    # σ√T = 0 e forward exatamente no strike: 0/0. O limite usado (d1 = 0) dá preço 0, que é o certo.
    d1 = np.where(np.isnan(d1) & (vol_t == 0), 0.0, d1)
    return d1, d1 - vol_t, vol_t


def gbs(S, K, T, r, b, sigma, tipo="call"):
    """Preço no Black-Scholes generalizado (custo de carregamento ``b``)."""
    escalar = all(np.ndim(v) == 0 for v in (S, K, T, r, b, sigma, tipo))
    S, K, T, r, b, sigma = (np.asarray(v, dtype=float) for v in (S, K, T, r, b, sigma))
    _validar(S, K, T, sigma)
    phi = sinal_tipo(tipo)
    d1, d2, _ = _d1_d2(S, K, T, b, sigma)
    preco = phi * (S * np.exp((b - r) * T) * ndtr(phi * d1) - K * np.exp(-r * T) * ndtr(phi * d2))
    return _saida(preco, escalar)


def gregas_gbs(S, K, T, r, b, sigma, tipo="call") -> dict:
    """Preço, delta, gamma, vega e theta no modelo generalizado (sem rho, que depende do modelo)."""
    escalar = all(np.ndim(v) == 0 for v in (S, K, T, r, b, sigma, tipo))
    S, K, T, r, b, sigma = (np.asarray(v, dtype=float) for v in (S, K, T, r, b, sigma))
    _validar(S, K, T, sigma)
    phi = sinal_tipo(tipo)
    d1, d2, vol_t = _d1_d2(S, K, T, b, sigma)
    carry, desc = np.exp((b - r) * T), np.exp(-r * T)
    n_d1, N1, N2 = _pdf(d1), ndtr(phi * d1), ndtr(phi * d2)
    positivo = vol_t > 0
    with np.errstate(divide="ignore", invalid="ignore"):
        gamma = np.where(positivo, carry * n_d1 / (S * vol_t), 0.0)
        decaimento = np.where(positivo, S * carry * n_d1 * sigma / (2.0 * np.sqrt(T)), 0.0)
    g = {
        "preco": phi * (S * carry * N1 - K * desc * N2),
        "delta": phi * carry * N1,
        "gamma": gamma,
        "vega": S * carry * n_d1 * np.sqrt(T),
        "theta": -decaimento - phi * (b - r) * S * carry * N1 - phi * r * K * desc * N2,
    }
    return {k: _saida(v, escalar) for k, v in g.items()}


# ---------------------------------------------------------------------------- Black-Scholes-Merton
def black_scholes(S, K, T, r, sigma, q=0.0, tipo="call"):
    """Opção europeia sobre ação/índice com dividend yield contínuo ``q`` (Merton, 1973)."""
    return gbs(S, K, T, r, np.subtract(r, q), sigma, tipo)


def gregas_black_scholes(S, K, T, r, sigma, q=0.0, tipo="call") -> dict:
    """Preço e gregas do Black-Scholes-Merton. Rho com q constante: φ·K·T·e^{-rT}·N(φ·d2)."""
    escalar = all(np.ndim(v) == 0 for v in (S, K, T, r, sigma, q, tipo))
    g = gregas_gbs(S, K, T, r, np.subtract(r, q), sigma, tipo)
    Sa, Ka, Ta, ra, sa = (np.asarray(v, dtype=float) for v in (S, K, T, r, sigma))
    phi = sinal_tipo(tipo)
    _, d2, _ = _d1_d2(Sa, Ka, Ta, ra - np.asarray(q, dtype=float), sa)
    g["rho"] = _saida(phi * Ka * Ta * np.exp(-ra * Ta) * ndtr(phi * d2), escalar)
    return g


# ---------------------------------------------------------------------------- Black-76
def black76(F, K, T, r, sigma, tipo="call"):
    """Opção europeia sobre futuro (Black, 1976): o futuro não custa nada para carregar (b = 0)."""
    return gbs(F, K, T, r, 0.0, sigma, tipo)


def gregas_black76(F, K, T, r, sigma, tipo="call") -> dict:
    """Preço e gregas do Black-76. Delta e gamma em relação ao futuro; rho = -T·V."""
    g = gregas_gbs(F, K, T, r, 0.0, sigma, tipo)
    rho = -np.asarray(T, dtype=float) * np.asarray(g["preco"])
    g["rho"] = float(rho) if np.ndim(rho) == 0 else rho
    return g


def paridade_put_call(S, K, T, r, q=0.0) -> float:
    """C - P pela paridade: S·e^{-qT} - K·e^{-rT} (no Black-76, use q = r e S = F)."""
    return S * np.exp(-q * T) - K * np.exp(-r * T)
