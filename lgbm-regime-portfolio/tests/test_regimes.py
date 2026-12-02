import numpy as np
import pandas as pd

from lgbm_regime.regimes import encontrar_periodo_regime_anterior, identificar_regimes_markov, suavizar_regimes

D = pd.bdate_range("2020-01-01", periods=12)


def test_suavizar_funde_blocos_curtos():
    r = pd.Series([1, 1, 1, 1, 0, 1, 1, 1, 0, 0, 0, 0], index=D)
    s = suavizar_regimes(r, min_periodos=3)
    assert s.tolist() == [1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0]


def test_periodo_regime_anterior():
    r = pd.Series([0, 0, 0, 1, 1, 1, 1, 0, 0, 1, 1, 1], index=D)
    # último bloco de bull antes da data alvo (índice 11) é o atual; o de bear é D[7]..D[8]
    assert encontrar_periodo_regime_anterior(r, D[-1], 0, min_anos=1, observacoes_por_ano=2) == (D[7], D[8])
    assert encontrar_periodo_regime_anterior(r, D[-1], 0, min_anos=1, observacoes_por_ano=3) is None


def test_markov_identifica_bull_como_regime_de_maior_media():
    rng = np.random.default_rng(42)
    ret = np.concatenate([rng.normal(0.004, 0.01, 150), rng.normal(-0.006, 0.03, 100), rng.normal(0.004, 0.01, 150)])
    regimes = identificar_regimes_markov(pd.Series(ret, index=pd.bdate_range("2015-01-01", periods=400)), 2, 6)
    assert regimes is not None
    assert regimes.iloc[:140].mean() > 0.9 and regimes.iloc[160:240].mean() < 0.1
