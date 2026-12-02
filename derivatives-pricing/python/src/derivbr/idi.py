"""Opção europeia sobre o IDI (Índice de DI da B3) num modelo lognormal simples.

O IDI acumula o CDI diariamente. Com a taxa pré ``r`` (base 252) até o vencimento, o IDI a termo é

    IDI_fwd = IDI_hoje · (1 + r)^(DU/252)

e a opção é precificada por Black-76 sobre o IDI a termo, descontada pela mesma taxa pré:

    call = IDI_hoje·N(d1) - K·(1 + r)^(-DU/252)·N(d2)

Limitação importante: aqui ``vol`` é a volatilidade anual do *nível do IDI* (pequena, tipicamente
abaixo de 2% a.a.). O mercado cota a vol da opção de IDI em termos de *taxa*, e a B3 usa um modelo
próprio para isso; a conversão entre as duas não está implementada. Serve para mostrar como a curva
pré entra na precificação, não para marcar opção de IDI a mercado.
"""
from __future__ import annotations

import numpy as np

from .black_scholes import black76, gregas_black76


def idi_a_termo(idi, du, taxa_pre):
    return np.asarray(idi, dtype=float) * np.power(1.0 + np.asarray(taxa_pre, dtype=float),
                                                   np.asarray(du, dtype=float) / 252.0)


def opcao_idi(idi, strike, du, taxa_pre, vol, tipo="call", gregas: bool = False):
    """Preço (ou dicionário de gregas, se ``gregas=True``) da opção sobre IDI."""
    T = np.asarray(du, dtype=float) / 252.0
    r = np.log1p(np.asarray(taxa_pre, dtype=float))
    fwd = idi_a_termo(idi, du, taxa_pre)
    if gregas:
        return gregas_black76(fwd, strike, T, r, vol, tipo)
    preco = black76(fwd, strike, T, r, vol, tipo)
    return preco
