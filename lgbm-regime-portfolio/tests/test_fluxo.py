"""Testes de ponta a ponta com dados sintéticos (sem Optuna, poucos rebalanceamentos)."""
from pathlib import Path

import pytest

from lgbm_regime.backtest import executar_backtest, parametros_iniciais
from lgbm_regime.config import carregar_config
from lgbm_regime.dados import carregar_dados
from lgbm_regime.pipeline import gerar_relatorio
from lgbm_regime.recomendacao import gerar_proxima_carteira

RAIZ = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("arquivo", ["config.yaml", "config_original.yaml"])
def test_configs_validas(arquivo):
    assert carregar_config(RAIZ / "config" / arquivo).modelo.horizonte == 5


def test_chave_desconhecida_e_rejeitada(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "c.yaml").write_text("dados: {arquivo: x.csv, coluna_errada: 1}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="chaves desconhecidas"):
        carregar_config(tmp_path / "config" / "c.yaml")


def test_nao_negociaveis_ficam_fora_do_universo(cfg):
    dados = carregar_dados(cfg)
    assert not {"VIX", "Nasdaq", "IBX100", "IBOV", "CDI"} & set(dados.universo)
    assert len(dados.universo) == 6


def test_backtest_relatorio_e_recomendacao(cfg):
    dados = carregar_dados(cfg)
    params = parametros_iniciais(dados, cfg)
    res = executar_backtest(dados, params, cfg, retomar=False, ultimas=4)
    assert len(res.carteira) == 4 and res.carteira["cumulativo"].notna().all()
    assert set(res.probabilidades["ticker"]) <= set(dados.universo)
    assert (res.posicoes.groupby("data_rebalance")["peso"].sum() <= 1 + 1e-9).all()
    for arq in ("carteira.csv", "posicoes.csv", "probabilidades.csv"):
        assert (cfg.pasta_saida / arq).exists()

    # retomada: nada novo a simular -> mesmos resultados
    res2 = executar_backtest(dados, params, cfg, retomar=True, ultimas=4)
    assert len(res2.carteira) == 4

    gerar_relatorio(res, dados, cfg)
    assert (cfg.pasta_saida / "relatorio.html").stat().st_size > 10_000

    tabela = gerar_proxima_carteira(dados, params, cfg)
    assert set(tabela.columns) == {"ticker", "probabilidade", "peso", "mudanca"}
