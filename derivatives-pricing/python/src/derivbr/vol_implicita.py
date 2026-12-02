"""Volatilidade implícita por Brent, com checagem dos limites de não arbitragem.

O preço é monótono crescente na vol, então a raiz é única quando existe. Antes de procurar, o preço
é comparado com os limites do modelo:

    call: max(S·e^{(b-r)T} - K·e^{-rT}, 0) ≤ C ≤ S·e^{(b-r)T}
    put:  max(K·e^{-rT} - S·e^{(b-r)T}, 0) ≤ P ≤ K·e^{-rT}

Fora deles (ou fora do intervalo [vol_min, vol_max]) não há vol que explique o preço e o resultado é
NaN, com o motivo disponível em ``vol_implicita_detalhada``. Nunca devolvemos um número inventado.

Atenção: muito dentro ou muito fora do dinheiro a vega é quase zero e a vol implícita fica mal
condicionada (um centavo no preço muda muito a vol). Isso é do problema, não do método.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import brentq

from .black_scholes import gbs, sinal_tipo

VOL_MIN = 1e-4   # 0,01% a.a.
VOL_MAX = 5.0    # 500% a.a.


@dataclass(frozen=True)
class ResultadoVol:
    vol: float
    motivo: str  # "ok" ou a razão de não haver solução


def limites_sem_arbitragem(S, K, T, r, b, tipo="call") -> tuple[float, float]:
    """(mínimo, máximo) do preço de uma opção europeia no modelo generalizado."""
    fwd_desc, k_desc = S * np.exp((b - r) * T), K * np.exp(-r * T)
    if sinal_tipo(tipo) > 0:
        return max(fwd_desc - k_desc, 0.0), fwd_desc
    return max(k_desc - fwd_desc, 0.0), k_desc


def vol_implicita_detalhada(preco, S, K, T, r, b, tipo="call", vol_min=VOL_MIN, vol_max=VOL_MAX,
                            tol=1e-12, max_iter=200) -> ResultadoVol:
    """Vol implícita de uma opção (escalar), com o motivo quando não há solução."""
    if not (np.isfinite(preco) and preco > 0):
        return ResultadoVol(np.nan, "preço ausente ou não positivo")
    if T <= 0:
        return ResultadoVol(np.nan, "opção vencida (T <= 0)")
    minimo, maximo = limites_sem_arbitragem(S, K, T, r, b, tipo)
    folga = 1e-12 * max(1.0, maximo)
    if preco <= minimo + folga:
        return ResultadoVol(np.nan, f"preço no ou abaixo do valor intrínseco descontado ({minimo:.6g})")
    if preco >= maximo - folga:
        return ResultadoVol(np.nan, f"preço no ou acima do limite superior ({maximo:.6g})")

    def erro(vol):
        return gbs(S, K, T, r, b, vol, tipo) - preco

    e_min, e_max = erro(vol_min), erro(vol_max)
    if e_min > 0:
        return ResultadoVol(np.nan, f"vol abaixo de {vol_min:.2%}")
    if e_max < 0:
        return ResultadoVol(np.nan, f"vol acima de {vol_max:.0%}")
    vol = brentq(erro, vol_min, vol_max, xtol=tol, rtol=4 * np.finfo(float).eps, maxiter=max_iter)
    return ResultadoVol(float(vol), "ok")


def vol_implicita(preco, S, K, T, r, q=0.0, tipo="call", modelo="black_scholes", **kwargs):
    """Vol implícita (vetorizada). ``modelo`` = "black_scholes" (S = ação, q = dividend yield) ou
    "black76" (S = futuro, q ignorado). Devolve NaN onde não há solução."""
    if modelo not in ("black_scholes", "black76"):
        raise ValueError(f"modelo desconhecido: {modelo}")
    escalar = all(np.ndim(v) == 0 for v in (preco, S, K, T, r, q, tipo))
    arrays = np.broadcast_arrays(*(np.asarray(v, dtype=float) for v in (preco, S, K, T, r, q)),
                                 np.asarray(tipo, dtype=str))
    p, s, k, t, rr, qq, tp = (a.ravel() for a in arrays)
    b = np.zeros_like(rr) if modelo == "black76" else rr - qq
    vols = np.array([vol_implicita_detalhada(p[i], s[i], k[i], t[i], rr[i], b[i], tp[i], **kwargs).vol
                     for i in range(p.size)])
    return float(vols[0]) if escalar else vols.reshape(arrays[0].shape)
