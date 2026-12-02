"""Fixtures: o cenário sintético inteiro é gerado num diretório temporário (testes isolados do repo)."""
import os
import sys
from pathlib import Path

import pytest
import yaml

RAIZ = Path(os.path.abspath(__file__)).parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))

import cenario  # noqa: E402
from gerar_exemplos import gerar_arquivos  # noqa: E402
from seed_banco import criar_banco  # noqa: E402

from recon.config import carregar_config  # noqa: E402
from recon.motor import Conciliador  # noqa: E402


@pytest.fixture(scope="session")
def ambiente(tmp_path_factory):
    """Gera exemplos + banco em tmp e devolve o caminho de uma config apontando para lá."""
    base = tmp_path_factory.mktemp("recon")
    gerar_arquivos(base / "exemplos")
    criar_banco(base / "data" / "sistema_interno.db")
    cfg = yaml.safe_load((RAIZ / "config" / "config.example.yaml").read_text(encoding="utf-8"))
    cfg["caminhos"] = {
        "carteiras_xml": str(base / "exemplos" / "adm"),
        "broker_api_mock": str(base / "exemplos" / "broker_api"),
        "extratos_ibkr": str(base / "exemplos" / "ibkr"),
        "banco_sqlite": str(base / "data" / "sistema_interno.db"),
        "log": None,
    }
    arq = base / "config.yaml"
    arq.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return arq


@pytest.fixture(scope="session")
def config(ambiente):
    return carregar_config(ambiente)


@pytest.fixture(scope="session")
def conciliador(config):
    return Conciliador.de_config(config)


@pytest.fixture(scope="session")
def quebras(conciliador):
    """Resultado do dia com quebras propositais, por fundo."""
    return {f: conciliador.conciliar(f, cenario.DATA_QUEBRAS) for f in ("ALFA", "BETA", "GLOBAL")}


def linhas(resultado: dict, classe: str) -> dict:
    """Linhas de uma classe indexadas pelo ativo."""
    bloco = next(c for c in resultado["classes"] if c["key"] == classe)
    return {r["ativo"]: r for r in bloco["rows"]}
