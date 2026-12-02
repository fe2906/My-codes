import numpy as np
import pandas as pd
import pytest

from derivbr import SuperficieVol, gregas_black_scholes, opcao_idi, superficie_sintetica
from derivbr.idi import idi_a_termo


# ---------------------------------------------------------------------------- IDI
def test_opcao_idi_paridade_put_call():
    idi, k, du, taxa, vol = 10_000.0, 10_300.0, 63, 0.1365, 0.01
    c = opcao_idi(idi, k, du, taxa, vol, "call")
    p = opcao_idi(idi, k, du, taxa, vol, "put")
    assert c - p == pytest.approx(idi - k * (1 + taxa) ** (-du / 252), abs=1e-9)


def test_opcao_idi_sem_vol_e_intrinseco_do_termo():
    idi, du, taxa = 10_000.0, 126, 0.13
    fwd = idi_a_termo(idi, du, taxa)
    desc = (1 + taxa) ** (-du / 252)
    assert opcao_idi(idi, fwd - 10, du, taxa, 0.0) == pytest.approx(10 * desc)
    assert opcao_idi(idi, fwd + 10, du, taxa, 0.0) == 0.0
    assert set(opcao_idi(idi, fwd, du, taxa, 0.01, gregas=True)) >= {"preco", "delta", "vega"}


# ---------------------------------------------------------------------------- superfície
@pytest.fixture(scope="module")
def sup():
    return SuperficieVol(superficie_sintetica())


def test_superficie_sintetica_completa_e_com_skew(sup):
    df = superficie_sintetica()
    assert len(df) == len(sup.dus) * len(sup.deltas) and (df["vol"] > 0).all()
    assert np.all(np.diff(sup.dus) > 0) and np.all(np.diff(sup.deltas) > 0)   # eixos ordenados
    assert np.all(sup.matriz[:, -1] > sup.matriz[:, 0])                     # vol maior nos strikes baixos


def test_interpolacao_reproduz_a_grade_e_nao_extrapola(sup):
    du, de = np.meshgrid(sup.dus, sup.deltas, indexing="ij")
    np.testing.assert_allclose(sup.vol(du, de), sup.matriz, atol=1e-14)
    assert sup.vol(1, 0.01) == pytest.approx(sup.matriz[0, 0])
    assert sup.vol(5000, 0.99) == pytest.approx(sup.matriz[-1, -1])


def test_ordem_das_linhas_nao_importa(sup):
    embaralhada = superficie_sintetica().sample(frac=1.0, random_state=7)
    np.testing.assert_allclose(SuperficieVol(embaralhada).matriz, sup.matriz)


def test_vol_por_strike_e_ponto_fixo(sup):
    S, K, du, r = 50.0, 45.0, 63, 0.13
    vol = sup.vol_por_strike(S, K, du, r)
    T = du / 252
    d1 = (np.log(S / K) + (r + 0.5 * vol**2) * T) / (vol * np.sqrt(T))
    from scipy.special import ndtr
    assert vol == pytest.approx(sup.vol(du, float(ndtr(d1))), abs=1e-9)
    # strike baixo (put fora do dinheiro) tem vol maior que strike alto
    assert sup.vol_por_strike(S, 40.0, du, r) > sup.vol_por_strike(S, 60.0, du, r)
    # delta forward da call coerente com o delta do BS sem dividendos
    assert gregas_black_scholes(S, K, T, r, vol)["delta"] == pytest.approx(float(ndtr(d1)))


def test_superficie_incompleta_e_erro():
    df = superficie_sintetica().iloc[1:]
    with pytest.raises(ValueError):
        SuperficieVol(df)
    with pytest.raises(ValueError):
        SuperficieVol(pd.DataFrame({"du": [21], "delta": [0.5]}))
