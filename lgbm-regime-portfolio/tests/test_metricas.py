import numpy as np
import pandas as pd
import pytest

from lgbm_regime.metricas import avaliar_previsoes, calcular_metricas, periodos_por_ano, taxa_acerto_carteira


def test_anualizacao_usa_periodos_de_rebalanceamento():
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0.003, 0.02, 500))
    m = calcular_metricas(r, horizonte=5)
    assert periodos_por_ano(5) == pytest.approx(50.4)
    assert m["Volatilidade anual"] == pytest.approx(r.std() * np.sqrt(50.4))
    assert m["Sharpe (sobre zero)"] == pytest.approx(r.mean() / r.std() * np.sqrt(50.4))


def test_sharpe_sobre_cdi_menor_que_sobre_zero():
    rng = np.random.default_rng(1)
    r = pd.Series(rng.normal(0.004, 0.02, 300))
    m = calcular_metricas(r, 5, rf=pd.Series(0.002, index=r.index))
    assert m["Sharpe (sobre o CDI)"] < m["Sharpe (sobre zero)"]


def test_taxa_de_acerto_so_conta_periodos_investidos():
    carteira = pd.DataFrame({"data_rebalance": pd.to_datetime(["2020-01-01", "2020-01-08", "2020-01-15"]),
                             "retorno": [0.01, 0.0, -0.02]},
                            index=pd.to_datetime(["2020-01-08", "2020-01-15", "2020-01-22"]))
    posicoes = pd.DataFrame({"data_rebalance": pd.to_datetime(["2020-01-01", "2020-01-15"]), "ticker": ["A", "B"]})
    acerto = taxa_acerto_carteira(carteira, posicoes)
    assert acerto["acertou"].tolist() == [1, 0]


def test_avaliacao_com_previsao_perfeita_tem_auc_1():
    datas = pd.bdate_range("2021-01-01", periods=30)
    precos = pd.DataFrame({"A": np.r_[np.linspace(10, 20, 15), np.linspace(20, 10, 15)],
                           "B": np.r_[np.linspace(20, 10, 15), np.linspace(10, 20, 15)]}, index=datas)
    fut = precos.shift(-5) / precos - 1
    linhas = [{"data_rebalance": datas[i + 1], "ticker": t, "probabilidade": float(fut.iloc[i][t] > 0)}
              for i in range(20) for t in "AB"]
    m = avaliar_previsoes(pd.DataFrame(linhas), precos, horizonte=5, retorno_alvo=0.0, prob_minima=0.55)
    assert m["AUC"] == pytest.approx(1.0)
