import numpy as np
import pandas as pd
import pytest

from lgbm_regime.carteira import (calcular_pesos, filtrar_por_correlacao, limiar_correlacao_dinamico,
                                  retorno_periodo, selecionar_por_probabilidade)
from lgbm_regime.config import FiltroCorrelacaoCfg


def test_selecao_por_probabilidade():
    probs = pd.Series({"A": 0.9, "B": 0.56, "C": 0.54, "D": 0.7})
    assert selecionar_por_probabilidade(probs, 0.55, 10) == ["A", "D", "B"]
    assert selecionar_por_probabilidade(probs, 0.55, 2) == ["A", "D"]


def test_pesos_limitados_e_caixa():
    assert calcular_pesos(list("ABC"), 0.10).sum() == pytest.approx(0.30)      # 70% em caixa
    assert calcular_pesos(list("ABCDEFGHIJKL"), 0.10).iloc[0] == pytest.approx(1 / 12)


def test_filtro_remove_o_mais_correlacionado():
    rng = np.random.default_rng(0)
    datas = pd.bdate_range("2021-01-01", periods=120)
    base = rng.normal(0, 0.01, 120)
    precos = pd.DataFrame({
        "A": 100 * np.exp(np.cumsum(base)),
        "B": 100 * np.exp(np.cumsum(base + rng.normal(0, 0.001, 120))),
        "C": 100 * np.exp(np.cumsum(base + rng.normal(0, 0.001, 120))),
        "D": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 120))),
        "E": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 120))),
    }, index=datas)
    cfg = FiltroCorrelacaoCfg(min_ativos=3)
    finais = filtrar_por_correlacao(precos, list("ABCDE"), datas[-1], limiar=0.3, cfg=cfg)
    assert len(finais) >= 3 and {"D", "E"} <= set(finais)
    assert len({"A", "B", "C"} & set(finais)) < 3


def test_limiar_dinamico_responde_a_vol():
    rng = np.random.default_rng(1)
    cfg = FiltroCorrelacaoCfg()
    calmo_depois_estresse = np.concatenate([rng.normal(0, 0.01, 400), rng.normal(0, 0.04, 60)])
    estresse_depois_calmo = np.concatenate([rng.normal(0, 0.03, 400), rng.normal(0, 0.003, 60)])
    serie = lambda r: pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range("2018-01-01", periods=len(r)))
    assert limiar_correlacao_dinamico(serie(calmo_depois_estresse), cfg) == cfg.limiar_vol_alta
    assert limiar_correlacao_dinamico(serie(estresse_depois_calmo), cfg) == cfg.limiar_vol_baixa


def test_retorno_do_periodo_com_custo():
    d = pd.bdate_range("2022-01-03", periods=6)
    precos = pd.DataFrame({"A": [10, 10, 10, 10, 10, 11.0], "B": [20, 20, 20, 20, 20, 18.0]}, index=d)
    _, bruto, liquido = retorno_periodo(precos, pd.Series({"A": 0.1, "B": 0.1}), d[0], d[5], custo=0.0005)
    assert bruto == pytest.approx(0.1 * 0.10 + 0.1 * -0.10)
    assert liquido == pytest.approx(bruto - 0.0005)
