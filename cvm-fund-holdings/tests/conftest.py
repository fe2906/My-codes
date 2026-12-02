import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

from gerar_exemplo_sintetico import gerar  # noqa: E402
from cvm_holdings.config import carregar_config  # noqa: E402


@pytest.fixture(scope="session")
def exemplo(tmp_path_factory):
    """Exemplo sintético gerado do zero numa pasta temporária (não depende dos arquivos versionados)."""
    destino = tmp_path_factory.mktemp("exemplo")
    gerar(destino, seed=7)
    return destino


@pytest.fixture
def cfg_exemplo(tmp_path, exemplo):
    c = carregar_config(RAIZ / "config" / "exemplo.yaml")
    c.pastas.dados = str(tmp_path / "data")
    c.pastas.saida = str(tmp_path / "saida")
    c.cvm.pasta_local = str(exemplo / "cvm")
    c.precos.arquivo_csv = str(exemplo / "precos_sinteticos.csv")
    return c
