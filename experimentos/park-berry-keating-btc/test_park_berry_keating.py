import numpy as np
import pytest
from scipy.special import exp1

from park_berry_keating import LINHA_CRITICA, estado_de_energia, meia_largura_banda


def test_estado_centrado_na_linha_critica():
    precos = np.array([100.0, 110.0, 90.0, 120.0])
    estado = estado_de_energia(precos)
    assert estado.mean() == pytest.approx(LINHA_CRITICA)
    assert estado[1] - estado[0] == pytest.approx(0.1 * np.log(1.1))


def test_banda_usa_integral_exponencial():
    assert meia_largura_banda(252, 15) == pytest.approx(np.sqrt(exp1(1 / 252)) / 15)
    assert meia_largura_banda(504) > meia_largura_banda(252)   # E1 cresce quando beta diminui
