"""Os arquivos de exemplo versionados em exemplos/ têm de bater com o gerador (cenário único)."""
import os
from pathlib import Path

import pytest

from gerar_exemplos import gerar_arquivos

RAIZ = Path(os.path.abspath(__file__)).parents[1]


def test_exemplos_versionados_em_dia(tmp_path):
    gerados = gerar_arquivos(tmp_path)
    assert len(gerados) == 12
    for g in gerados:
        versionado = RAIZ / "exemplos" / g.relative_to(tmp_path)
        if not versionado.exists():
            pytest.fail(f"falta o exemplo versionado {versionado.relative_to(RAIZ)}: rode scripts/gerar_exemplos.py")
        assert versionado.read_bytes() == g.read_bytes(), f"{versionado.name} desatualizado"
