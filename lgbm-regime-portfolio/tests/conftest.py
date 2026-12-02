import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

from gerar_dados_sinteticos import gerar  # noqa: E402
from lgbm_regime.config import carregar_config  # noqa: E402


@pytest.fixture(scope="session")
def precos_sinteticos():
    return gerar(n_ativos=6, inicio="2016-01-01", fim="2019-12-31", seed=3)


@pytest.fixture
def cfg(tmp_path, precos_sinteticos):
    arquivo = tmp_path / "precos.csv"
    precos_sinteticos.to_csv(arquivo)
    c = carregar_config(RAIZ / "config" / "config.yaml")
    c.dados.arquivo = str(arquivo)
    c.saida.pasta = str(tmp_path / "out")
    c.saida.pasta_parametros = str(tmp_path / "out" / "parametros")
    c.modelo.parametros_fixos["n_estimators"] = 40      # rápido para teste
    c.otimizacao.trials = 0                             # sem Optuna nos testes de fluxo
    return c
