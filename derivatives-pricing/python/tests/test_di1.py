from datetime import date

import numpy as np
import pytest

from derivbr import CalendarioBR, codigo_di1, dv01_di1, proximos_contratos, pu_di1, taxa_di1, vencimento_di1


@pytest.fixture(scope="module")
def cal():
    return CalendarioBR()


def test_pu_e_taxa_valores_conhecidos():
    assert pu_di1(0.10, 252) == pytest.approx(100_000 / 1.10)
    assert pu_di1(0.10, 252, casas_pu=2) == 90909.09
    assert taxa_di1(100_000 / 1.10, 252) == pytest.approx(0.10, abs=1e-14)
    assert pu_di1(0.1365, 0) == 100_000.0


def test_ida_e_volta_vetorizada():
    du = np.array([1, 21, 252, 1000, 2520])
    taxas = np.array([0.1365, 0.135, 0.128, 0.12, 0.115])
    np.testing.assert_allclose(taxa_di1(pu_di1(taxas, du), du), taxas, atol=1e-13)


def test_dv01_igual_a_diferenca_finita():
    taxa, du = 0.13, 504
    fd = (pu_di1(taxa + 1e-6, du) - pu_di1(taxa - 1e-6, du)) / 2e-6 * 1e-4
    assert dv01_di1(taxa, du) == pytest.approx(fd, rel=1e-8)
    assert dv01_di1(taxa, du) < 0


def test_vencimentos(cal):
    assert vencimento_di1("F27", cal) == date(2027, 1, 4)     # 01/01/2027 é feriado (sexta)
    assert vencimento_di1("DI1N26", cal) == date(2026, 7, 1)
    assert codigo_di1(date(2027, 1, 4)) == "F27"
    with pytest.raises(ValueError):
        vencimento_di1("A27", cal)


def test_proximos_contratos(cal):
    lista = proximos_contratos(date(2026, 12, 1), 3, cal)
    assert [c for c, _, _ in lista] == ["F27", "G27", "H27"]  # dezembro/26 venceu hoje (DU = 0) e fica de fora
    assert all(du > 0 for _, _, du in lista)
    assert [c for c, _, _ in proximos_contratos(date(2026, 12, 1), 2, cal, meses="FN")] == ["F27", "N27"]
