"""Fluxo de ponta a ponta da demonstração, offline, com os arquivos sintéticos de exemplos/."""
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from derivbr.demo import executar

RAIZ = Path(__file__).resolve().parents[2]


def test_demonstracao_offline(tmp_path):
    cfg = yaml.safe_load((RAIZ / "python" / "config.yaml").read_text(encoding="utf-8"))
    ex = RAIZ / "exemplos"
    cfg["data_base"] = "2026-11-30"
    cfg["curva"]["arquivo"] = str(ex / "curva_pre_sintetica.csv")
    cfg["opcoes"]["arquivo"] = str(ex / "opcoes_exemplo.csv")
    cfg["superficie"]["arquivo"] = str(ex / "superficie_vol_sintetica.csv")
    cfg["saida"]["pasta"] = str(tmp_path / "saida")
    caminho = tmp_path / "config.yaml"
    caminho.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

    relatorio = executar(caminho, offline=True)

    html = relatorio.read_text(encoding="utf-8")
    assert "Curva pré" in html and "DI1F27" in html and "SINTÉTICO" in html
    op = pd.read_csv(tmp_path / "saida" / "opcoes_precificadas.csv")
    linha = op.set_index("id")
    # o prêmio observado foi gerado com vol 32%: a vol implícita tem de voltar perto disso (prêmio com 2 casas)
    assert abs(linha.loc["acao_call_atm", "vol_implicita"] - 0.32) < 5e-4
    assert np.isnan(linha.loc["acao_call_arbitragem", "vol_implicita"])
    assert "intrínseco" in linha.loc["acao_call_arbitragem", "obs_vol_implicita"]
    di1 = pd.read_csv(tmp_path / "saida" / "di1.csv")
    assert (di1["pu"] < 100_000).all() and di1["du"].is_monotonic_increasing
