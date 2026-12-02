"""Ponta a ponta: pipeline Python completo e, se houver R na máquina, núcleo R + paridade + testes R."""
from __future__ import annotations

import subprocess

import pandas as pd
import pytest

from risk_engine import nucleo_r, pipeline
from risk_engine import rompimentos as rmp

from conftest import RAIZ

RSCRIPT = nucleo_r.localizar_rscript()
precisa_r = pytest.mark.skipif(RSCRIPT is None, reason="R não instalado (defina RSCRIPT para rodar)")


def test_pipeline_sem_r(cfg_temporaria):
    ok = pipeline.tudo(cfg_temporaria, sem_r=True)
    out = cfg_temporaria.pasta_saida
    assert ok and (out / "relatorio.html").exists() and not (out / "paridade.csv").exists()
    html = (out / "relatorio.html").read_text(encoding="utf-8")
    assert "espelho Python" in html and "Controle de limites" in html
    estado = rmp.carregar(cfg_temporaria.caminho(cfg_temporaria.limites.arquivo_estado))
    status = pd.read_csv(out / "limites_status.csv")
    assert len(estado["ativos"]) == (status["status"] == "ROMPIDO").sum()
    # rodar de novo no mesmo dia: nada novo, nenhuma notificação repetida
    pipeline.etapa_limites(cfg_temporaria)
    estado2 = rmp.carregar(cfg_temporaria.caminho(cfg_temporaria.limites.arquivo_estado))
    assert all(e["notificacoes"] == 1 for e in estado2["ativos"].values())


@precisa_r
def test_paridade_r_python(cfg_temporaria):
    pipeline.etapa_nucleo_r(cfg_temporaria)
    pipeline.etapa_espelho(cfg_temporaria)
    df, resumo, ok = pipeline.etapa_paridade(cfg_temporaria)
    assert ok, df[~df["ok"]].head(20).to_string()
    assert (df["presente_em"] == "ambos").all()
    assert set(resumo["arquivo"]) >= {"risco_resumo.csv", "risco_componentes.csv", "liquidez_curva.csv",
                                      "liquidez_aum.csv"}
    # as métricas pedidas na especificação estão na comparação
    metricas = set(df.loc[df["arquivo"] == "risco_resumo.csv", "chave"].str.split("|").str[1])
    assert {"var_param_95", "vol_ewma_anual", "es_hist_es_1a_95", "es_gauss_es_12a_99.966"} <= metricas


@precisa_r
def test_testes_do_nucleo_r():
    proc = subprocess.run([RSCRIPT, "--vanilla", str(RAIZ / "R" / "tests" / "testar_risco.R")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-2000:]
    assert "0 falha(s)" in proc.stdout
