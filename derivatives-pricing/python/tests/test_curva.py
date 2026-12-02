from datetime import date

import numpy as np
import pytest

from derivbr import CalendarioBR, CurvaPre, curva_sintetica, nelson_siegel, pu_di1

DU = np.array([1, 21, 63, 126, 252, 504, 1008, 2520], dtype=float)
TX = np.array([0.1365, 0.1370, 0.1380, 0.1360, 0.1310, 0.1250, 0.1200, 0.1180])


@pytest.mark.parametrize("metodo", ["flat_forward", "spline"])
def test_reproduz_os_vertices(metodo):
    c = CurvaPre(DU, TX, metodo)
    np.testing.assert_allclose(c.taxa(DU), TX, atol=1e-14)
    np.testing.assert_allclose(c.fator(DU), (1 + TX) ** (DU / 252), rtol=1e-13)
    np.testing.assert_allclose(c.pu_di1(DU), pu_di1(TX, DU), rtol=1e-13)


def test_flat_forward_tem_termo_constante_entre_vertices():
    c = CurvaPre(DU, TX)
    for a, b in zip(DU[:-1], DU[1:]):
        termo_segmento = c.taxa_termo(a, b)
        meio = np.linspace(a + 1, b - 1, 5)
        np.testing.assert_allclose(c.taxa_termo(a, meio), termo_segmento, atol=1e-13)
        np.testing.assert_allclose(c.taxa_termo(meio, b), termo_segmento, atol=1e-13)


def test_flat_forward_e_log_linear_no_fator():
    c = CurvaPre(DU, TX)
    du = 90.0  # entre 63 e 126
    w = (du - 63) / (126 - 63)
    esperado = np.exp((1 - w) * np.log(c.fator(63)) + w * np.log(c.fator(126)))
    assert c.fator(du) == pytest.approx(esperado, rel=1e-14)


def test_pontas_da_curva():
    c = CurvaPre(DU[1:], TX[1:])  # primeiro vértice em 21 DU
    assert c.taxa(5) == pytest.approx(TX[1], abs=1e-14)       # antes do 1º vértice: taxa do 1º vértice
    assert c.taxa(0) == pytest.approx(TX[1])                  # DU = 0: limite
    assert c.fator_desconto(0) == 1.0
    ultimo_termo = c.taxa_termo(DU[-2], DU[-1])
    assert c.taxa_termo(DU[-1], DU[-1] + 500) == pytest.approx(ultimo_termo, abs=1e-13)
    s = c.com_metodo("spline")
    assert s.taxa(5000) == pytest.approx(TX[-1]) and s.taxa(3) == pytest.approx(TX[1])


def test_fator_de_desconto_decrescente_com_taxas_positivas():
    du = np.arange(0, 3000, 7.0)
    for metodo in ("flat_forward", "spline"):
        assert np.all(np.diff(CurvaPre(DU, TX, metodo).fator_desconto(du)) < 0)


def test_um_vertice_so_e_taxa_constante():
    c = CurvaPre([252], [0.12])
    np.testing.assert_allclose(c.taxa([1, 100, 252, 1000]), 0.12, atol=1e-14)


def test_de_di1_por_codigo():
    cal = CalendarioBR()
    base = date(2026, 12, 1)
    c = CurvaPre.de_di1(base, ["N27", "F27", "F28"], [0.1340, 0.1350, 0.1300], cal, taxa_curta=0.1365)
    du_f27 = cal.dias_uteis(base, date(2027, 1, 4))
    assert c.du[0] == 1 and c.taxa(du_f27) == pytest.approx(0.1350, abs=1e-14)
    assert c.taxa_em(date(2027, 1, 4)) == pytest.approx(0.1350, abs=1e-14)


def test_validacoes():
    with pytest.raises(ValueError):
        CurvaPre([21, 21], [0.1, 0.1])
    with pytest.raises(ValueError):
        CurvaPre([0, 21], [0.1, 0.1])
    with pytest.raises(ValueError):
        CurvaPre([21], [0.1], "linear")
    with pytest.raises(ValueError):
        CurvaPre(DU, TX).taxa_termo(100, 50)


def test_nelson_siegel_e_curva_sintetica():
    assert nelson_siegel(1e-9, 0.115, 0.025, -0.02, 1.5) == pytest.approx(0.14, abs=1e-8)  # β0 + β1
    assert nelson_siegel(252 * 500, 0.115, 0.025, -0.02, 1.5) == pytest.approx(0.115, abs=1e-3)
    du, tx = curva_sintetica()
    assert np.all(np.diff(du) > 0) and tx[0] > tx[-1]
