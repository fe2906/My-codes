import numpy as np
import pytest

from derivbr import black76, black_scholes, gregas_black_scholes, vol_implicita, vol_implicita_detalhada


def test_recupera_a_vol_do_exemplo_do_hull():
    assert vol_implicita(4.759422392871532, 42, 40, 0.5, 0.10) == pytest.approx(0.20, abs=1e-10)


@pytest.mark.parametrize("tipo", ["call", "put"])
@pytest.mark.parametrize("K", [35.0, 45.0, 50.0, 55.0, 70.0])
@pytest.mark.parametrize("T", [0.05, 0.5, 2.0])
@pytest.mark.parametrize("sigma", [0.08, 0.30, 1.20])
def test_ida_e_volta_black_scholes(tipo, K, T, sigma):
    S, r, q = 50.0, 0.12, 0.03
    preco = black_scholes(S, K, T, r, sigma, q, tipo)
    vega = gregas_black_scholes(S, K, T, r, sigma, q, tipo)["vega"]
    iv = vol_implicita(preco, S, K, T, r, q, tipo)
    if vega >= 1e-4:
        assert iv == pytest.approx(sigma, abs=1e-8)
    else:
        # vega desprezível: a vol fica mal condicionada (o preço quase não depende dela). O que dá para
        # exigir é que a vol encontrada reproduza o preço, ou NaN se o preço colou no valor intrínseco.
        assert np.isnan(iv) or black_scholes(S, K, T, r, iv, q, tipo) == pytest.approx(preco, abs=1e-10)


@pytest.mark.parametrize("tipo", ["call", "put"])
def test_ida_e_volta_black76_vetorizado(tipo):
    F, T, r = 130_000.0, 0.3, 0.13
    K = np.array([120_000.0, 130_000.0, 140_000.0])
    sig = np.array([0.25, 0.20, 0.18])
    precos = black76(F, K, T, r, sig, tipo)
    np.testing.assert_allclose(vol_implicita(precos, F, K, T, r, tipo=tipo, modelo="black76"), sig, atol=1e-9)


def test_preco_abaixo_do_intrinseco_nao_tem_vol():
    intrinseco = 50 - 40 * np.exp(-0.10 * 0.1)
    r = vol_implicita_detalhada(intrinseco - 0.5, 50, 40, 0.1, 0.10, 0.10, "call")
    assert np.isnan(r.vol) and "intrínseco" in r.motivo


def test_preco_acima_do_limite_superior_nao_tem_vol():
    r = vol_implicita_detalhada(51.0, 50, 40, 0.5, 0.10, 0.10, "call")  # call não vale mais que o ativo
    assert np.isnan(r.vol) and "superior" in r.motivo
    assert np.isnan(vol_implicita(51.0, 50, 40, 0.5, 0.10))


def test_vol_fora_do_intervalo_de_busca():
    preco = black_scholes(50, 50, 0.5, 0.10, 3.0)
    r = vol_implicita_detalhada(preco, 50, 50, 0.5, 0.10, 0.10, "call", vol_max=2.0)
    assert np.isnan(r.vol) and "acima" in r.motivo


def test_preco_ausente_ou_vencida():
    assert np.isnan(vol_implicita(np.nan, 50, 50, 0.5, 0.1))
    assert np.isnan(vol_implicita(1.0, 50, 50, 0.0, 0.1))
