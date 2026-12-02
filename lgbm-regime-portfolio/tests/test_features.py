import numpy as np
import pandas as pd

from lgbm_regime.config import FeaturesCfg, ModeloCfg, SerieCorrelacao
from lgbm_regime.features import gerar_features, gerar_rotulos, montar_base_ml, variacao_pct

DATAS = pd.bdate_range("2020-01-01", periods=120)


def _feat_cfg():
    return FeaturesCfg(janela_correlacao=20, correlacoes={"ibov_corr": SerieCorrelacao("IBOV", "retorno"),
                                                          "di_corr": SerieCorrelacao("DI", "diferenca")})


def test_variacao_pct_preenche_buracos_como_pandas_2():
    s = pd.Series([np.nan, 1.0, np.nan, 2.0, 4.0])
    assert variacao_pct(s).tolist()[2:] == [0.0, 1.0, 1.0]


def test_rotulos_sem_futuro():
    preco = pd.Series(np.arange(1, 11, dtype=float))
    zero = gerar_rotulos(preco, horizonte=3, retorno_alvo=0.0, descartar_sem_futuro=False)
    nan = gerar_rotulos(preco, horizonte=3, retorno_alvo=0.0, descartar_sem_futuro=True)
    assert zero.tail(3).tolist() == [0, 0, 0]          # comportamento original
    assert nan.tail(3).isna().all() and nan.head(7).eq(1).all()


def test_features_ordem_e_correlacoes():
    rng = np.random.default_rng(0)
    bench = pd.DataFrame({"IBOV": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 120))),
                          "DI": 10 + np.cumsum(rng.normal(0, 0.02, 120))}, index=DATAS)
    preco = pd.Series(50 * np.exp(np.cumsum(rng.normal(0, 0.02, 120))), index=DATAS, name="X")
    f = gerar_features(preco, bench, _feat_cfg())
    assert list(f.columns) == ["ret_1d", "ret_5d", "vol_5d", "vol_20d", "momentum_5d", "momentum_20d",
                               "ibov_corr", "di_corr"]
    assert f["ibov_corr"].dropna().between(-1, 1).all()


def test_feature_omitida_sem_benchmark():
    bench = pd.DataFrame({"IBOV": np.linspace(100, 120, 120)}, index=DATAS)
    preco = pd.Series(np.linspace(10, 12, 120), index=DATAS)
    assert "di_corr" not in gerar_features(preco, bench, _feat_cfg()).columns


def test_tratamentos_de_nan():
    rng = np.random.default_rng(1)
    bench = pd.DataFrame({"IBOV": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 120)))}, index=DATAS)
    preco = pd.Series(50 * np.exp(np.cumsum(rng.normal(0, 0.02, 120))), index=DATAS)
    preco.iloc[:30] = np.nan                                  # ativo estreia no meio da série
    mod = ModeloCfg(horizonte=5, retorno_alvo=0.0, rotulo_sem_futuro="zero")
    zerar = montar_base_ml(preco, bench, _feat_cfg(), mod, tratamento_nan="zerar")
    so_preco = montar_base_ml(preco, bench, _feat_cfg(), mod, tratamento_nan="so_com_preco")
    assert len(zerar) == 120 and (zerar.iloc[:30].drop(columns="target") == 0).all().all()
    assert len(so_preco) == 90 and so_preco.index[0] == DATAS[30]
