import numpy as np
import pytest

from derivbr import black76, black_scholes, gregas_black76, gregas_black_scholes, paridade_put_call, taxa_continua


# ---------------------------------------------------------------------------- valores de livro
def test_hull_exemplo_black_scholes():
    # Hull, "Options, Futures and Other Derivatives": S=42, K=40, r=10%, σ=20%, T=0,5 -> c=4,76 e p=0,81
    assert black_scholes(42, 40, 0.5, 0.10, 0.20) == pytest.approx(4.7594, abs=1e-4)
    assert black_scholes(42, 40, 0.5, 0.10, 0.20, tipo="put") == pytest.approx(0.8086, abs=1e-4)


def test_hull_opcao_de_indice_com_dividend_yield():
    # Hull: índice 930, K=900, r=8%, q=3%, σ=20%, T=2 meses -> c=51,83
    assert black_scholes(930, 900, 2 / 12, 0.08, 0.20, q=0.03) == pytest.approx(51.83, abs=5e-3)


def test_hull_black76_put_sobre_futuro():
    # Hull: futuro 20, K=20, r=9%, σ=25%, T=4 meses -> put=1,12 (1,1166)
    assert black76(20, 20, 4 / 12, 0.09, 0.25, "put") == pytest.approx(1.1166, abs=1e-4)


def test_haug_black76_e_merton():
    # Haug, "The Complete Guide to Option Pricing Formulas"
    assert black76(19, 19, 0.75, 0.10, 0.28) == pytest.approx(1.7011, abs=1e-4)
    assert black_scholes(100, 95, 0.5, 0.10, 0.20, q=0.05, tipo="put") == pytest.approx(2.4648, abs=1e-4)


def test_hull_gregas():
    # Hull, exemplo das gregas: S=49, K=50, r=5%, σ=20%, T=20 semanas
    g = gregas_black_scholes(49, 50, 20 / 52, 0.05, 0.20)
    assert g["preco"] == pytest.approx(2.40, abs=5e-3)
    assert g["delta"] == pytest.approx(0.522, abs=5e-4)
    assert g["gamma"] == pytest.approx(0.066, abs=5e-4)
    assert g["vega"] == pytest.approx(12.1, abs=0.05)
    assert g["theta"] == pytest.approx(-4.31, abs=5e-3)
    assert g["rho"] == pytest.approx(8.91, abs=5e-3)


# ---------------------------------------------------------------------------- paridade put-call
@pytest.mark.parametrize("S,K,T,r,q,sigma", [
    (50, 50, 0.25, 0.12, 0.00, 0.30), (50, 40, 1.0, 0.10, 0.04, 0.45), (50, 65, 2.0, 0.13, 0.02, 0.20),
    (100, 100, 0.01, 0.05, 0.08, 0.80), (10, 15, 0.5, -0.01, 0.00, 0.25),
])
def test_paridade_put_call_black_scholes(S, K, T, r, q, sigma):
    c = black_scholes(S, K, T, r, sigma, q, "call")
    p = black_scholes(S, K, T, r, sigma, q, "put")
    assert c - p == pytest.approx(paridade_put_call(S, K, T, r, q), abs=1e-10)


@pytest.mark.parametrize("F,K", [(130_000, 132_000), (5.5, 5.4), (20, 20)])
def test_paridade_put_call_black76(F, K):
    T, r, sigma = 0.4, 0.12, 0.22
    c, p = black76(F, K, T, r, sigma, "call"), black76(F, K, T, r, sigma, "put")
    assert c - p == pytest.approx(np.exp(-r * T) * (F - K), rel=1e-12, abs=1e-10)


# ---------------------------------------------------------------------------- gregas x diferenças finitas
CASOS = [(50, 50, 0.25, 0.12, 0.00, 0.30), (50, 42, 0.8, 0.10, 0.03, 0.40), (50, 60, 1.5, 0.13, 0.05, 0.25)]


@pytest.mark.parametrize("tipo", ["call", "put"])
@pytest.mark.parametrize("S,K,T,r,q,sigma", CASOS)
def test_gregas_black_scholes_por_diferencas_finitas(S, K, T, r, q, sigma, tipo):
    g = gregas_black_scholes(S, K, T, r, sigma, q, tipo)

    def v(S=S, T=T, r=r, sigma=sigma):
        return black_scholes(S, K, T, r, sigma, q, tipo)

    hS, h = 1e-5 * S, 1e-5
    assert g["delta"] == pytest.approx((v(S=S + hS) - v(S=S - hS)) / (2 * hS), abs=1e-8)
    assert g["gamma"] == pytest.approx((v(S=S + hS) - 2 * v() + v(S=S - hS)) / hS**2, rel=1e-5, abs=1e-7)
    assert g["vega"] == pytest.approx((v(sigma=sigma + h) - v(sigma=sigma - h)) / (2 * h), rel=1e-6)
    assert g["rho"] == pytest.approx((v(r=r + h) - v(r=r - h)) / (2 * h), rel=1e-6)
    # theta = dV/dt = -dV/dT
    assert g["theta"] == pytest.approx(-(v(T=T + h) - v(T=T - h)) / (2 * h), rel=1e-5, abs=1e-6)


@pytest.mark.parametrize("tipo", ["call", "put"])
@pytest.mark.parametrize("F,K,T,r,sigma", [(100, 100, 0.5, 0.12, 0.25), (5.5, 5.0, 0.1, 0.13, 0.15)])
def test_gregas_black76_por_diferencas_finitas(F, K, T, r, sigma, tipo):
    g = gregas_black76(F, K, T, r, sigma, tipo)

    def v(F=F, T=T, r=r, sigma=sigma):
        return black76(F, K, T, r, sigma, tipo)

    hF, h = 1e-5 * F, 1e-5
    assert g["delta"] == pytest.approx((v(F=F + hF) - v(F=F - hF)) / (2 * hF), abs=1e-8)
    assert g["gamma"] == pytest.approx((v(F=F + hF) - 2 * v() + v(F=F - hF)) / hF**2, rel=1e-4)
    assert g["vega"] == pytest.approx((v(sigma=sigma + h) - v(sigma=sigma - h)) / (2 * h), rel=1e-6)
    assert g["rho"] == pytest.approx((v(r=r + h) - v(r=r - h)) / (2 * h), rel=1e-6)
    assert g["theta"] == pytest.approx(-(v(T=T + h) - v(T=T - h)) / (2 * h), rel=1e-5)


# ---------------------------------------------------------------------------- limites e convenções
def test_vencimento_e_vol_zero_dao_valor_intrinseco():
    assert black_scholes(55, 50, 0.0, 0.10, 0.30) == pytest.approx(5.0)
    assert black_scholes(45, 50, 0.0, 0.10, 0.30) == 0.0
    assert black_scholes(45, 50, 0.0, 0.10, 0.30, tipo="put") == pytest.approx(5.0)
    # vol zero: intrínseco do forward, descontado
    T, r, q = 1.0, 0.10, 0.02
    esperado = 50 * np.exp(-q * T) - 45 * np.exp(-r * T)
    assert black_scholes(50, 45, T, r, 0.0, q) == pytest.approx(esperado)
    g = gregas_black_scholes(50, 45, T, r, 0.0, q)
    assert g["gamma"] == 0.0 and g["vega"] == 0.0 and g["delta"] == pytest.approx(np.exp(-q * T))


def test_notacao_b3_compra_venda_e_vetorizacao():
    assert black_scholes(50, 50, 0.5, 0.1, 0.3, tipo="V") == black_scholes(50, 50, 0.5, 0.1, 0.3, tipo="put")
    assert black_scholes(50, 50, 0.5, 0.1, 0.3, tipo="C") == black_scholes(50, 50, 0.5, 0.1, 0.3, tipo="call")
    K = np.array([40.0, 50.0, 60.0])
    precos = black_scholes(50, K, 0.5, 0.1, 0.3, tipo=np.array(["call", "put", "call"]))
    assert precos.shape == (3,)
    assert precos[1] == pytest.approx(black_scholes(50, 50, 0.5, 0.1, 0.3, tipo="put"))
    assert np.all(np.diff(black_scholes(50, K, 0.5, 0.1, 0.3)) < 0)  # call cai com o strike


def test_entradas_invalidas():
    with pytest.raises(ValueError):
        black_scholes(-1, 50, 0.5, 0.1, 0.3)
    with pytest.raises(ValueError):
        black_scholes(50, 50, -0.5, 0.1, 0.3)
    with pytest.raises(ValueError):
        black_scholes(50, 50, 0.5, 0.1, 0.3, tipo="x")


def test_taxa_252_vira_continua_e_desconto_bate():
    taxa_252, du = 0.1365, 189
    r, T = taxa_continua(taxa_252), du / 252
    assert np.exp(-r * T) == pytest.approx((1 + taxa_252) ** (-du / 252), rel=1e-14)
