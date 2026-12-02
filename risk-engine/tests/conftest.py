from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

from risk_engine import dados, dados_sinteticos
from risk_engine.config import carregar_config

RAIZ = Path(os.path.abspath(__file__)).parents[1]
CONFIG = RAIZ / "config" / "config.yaml"


@pytest.fixture(scope="session")
def cfg():
    return carregar_config(CONFIG)


@pytest.fixture(scope="session")
def sinteticos(cfg):
    """Dados sintéticos gerados em memória com a seed da config."""
    return dados_sinteticos.gerar_tudo(cfg)


@pytest.fixture(scope="session")
def retornos(cfg, sinteticos):
    return dados.preparar_retornos(sinteticos["retornos"], "proxy_beta", cfg.dados.serie_proxy)


@pytest.fixture
def cfg_temporaria(tmp_path):
    """Cópia da config com saídas e estado numa pasta temporária (as entradas continuam em exemplos/).
    Editada como texto para manter o formato restrito que o parser do R lê."""
    texto = CONFIG.read_text(encoding="utf-8")
    trocas = {r"^  pasta: exemplos": f'  pasta: "{(RAIZ / "exemplos").as_posix()}"',
              r"^  pasta: outputs": f'  pasta: "{(tmp_path / "outputs").as_posix()}"',
              r"^  arquivo_estado: .*$": f'  arquivo_estado: "{(tmp_path / "outputs" / "estado.json").as_posix()}"'}
    for padrao, novo in trocas.items():
        texto, n = re.subn(padrao, novo, texto, count=1, flags=re.M)
        assert n == 1, padrao
    (tmp_path / "config").mkdir()
    arq = tmp_path / "config" / "config.yaml"
    arq.write_text(texto, encoding="utf-8")
    cfg = carregar_config(arq)
    assert yaml.safe_load(texto)["saida"]["pasta"] == (tmp_path / "outputs").as_posix()
    return cfg
