"""Orquestra as etapas: dados -> parâmetros -> backtest -> relatório -> próxima carteira."""
from __future__ import annotations

import logging
import time
from dataclasses import asdict
from datetime import datetime

import optuna
import pandas as pd

from . import metricas, relatorios
from .backtest import ResultadosBacktest, executar_backtest, parametros_iniciais, serie_regime
from .config import Config
from .dados import DadosMercado, carregar_dados
from .recomendacao import gerar_proxima_carteira, salvar_recomendacao
from .regimes import identificar_regimes_markov

log = logging.getLogger(__name__)


def configurar_log(cfg: Config, nivel: int = logging.INFO) -> None:
    cfg.pasta_saida.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=nivel, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(cfg.pasta_saida / "execucao.log", encoding="utf-8")],
                        force=True)
    optuna.logging.set_verbosity(optuna.logging.WARNING)


def gerar_relatorio(res: ResultadosBacktest, dados: DadosMercado, cfg: Config) -> dict[str, float]:
    h = cfg.modelo.horizonte
    carteira, precos = res.carteira, dados.precos
    cdi = precos.get(cfg.dados.coluna_cdi) if cfg.dados.coluna_cdi else None
    rf = metricas.retorno_cdi_por_periodo(carteira, cdi)
    m_total = metricas.calcular_metricas(carteira["retorno"], h, rf)

    ano = carteira.index.max().year
    no_ano = carteira[carteira.index.year == ano]
    m_ano = metricas.calcular_metricas(no_ano["retorno"], h, rf.reindex(no_ano.index) if rf is not None else None)

    # regimes para sombrear o gráfico (mesma série usada na re-otimização)
    col = cfg.dados.benchmark_regime
    serie = serie_regime(dados, cfg, pd.DatetimeIndex(sorted(carteira["data_rebalance"].unique())))
    regimes = identificar_regimes_markov(serie, cfg.regimes.k_regimes, cfg.regimes.min_periodos) \
        if serie is not None else None

    rolling = pd.DataFrame()
    if col in precos.columns:
        bench = metricas.retorno_benchmark_por_periodo(carteira, precos[col])
        rolling = metricas.metricas_rolling(carteira["retorno"], bench, cfg.relatorios.janela_rolling, h)

    acerto = metricas.taxa_acerto_carteira(carteira, res.posicoes)
    qualidade = metricas.avaliar_previsoes(res.probabilidades, precos, h, cfg.modelo.retorno_alvo,
                                           cfg.carteira.prob_minima)
    resumo_acerto = {"Períodos investidos": float(len(acerto)),
                     "Períodos com retorno positivo": acerto["acertou"].mean() if len(acerto) else float("nan")}
    parametros = {**{f"config.modelo.{k}": v for k, v in asdict(cfg.modelo).items()
                     if k not in {"parametros_fixos", "parametros_padrao"}},
                  **{f"config.carteira.{k}": v for k, v in asdict(cfg.carteira).items() if k != "filtro_correlacao"},
                  **{f"lgbm.{k}": v for k, v in res.parametros_finais.items()}}

    relatorios.salvar_relatorio(cfg.pasta_saida / "relatorio.html", [
        ("Performance", relatorios.grafico_performance(carteira, precos, res.posicoes, cfg.relatorios.benchmarks_grafico,
                                                       regimes)),
        ("Métricas - período completo", m_total),
        (f"Métricas - {ano}", m_ano),
        ("Métricas móveis", relatorios.grafico_rolling(rolling, cfg.relatorios.janela_rolling)),
        ("Distribuição dos retornos", relatorios.histograma(carteira["retorno"], h)),
        ("Taxa de acerto da carteira", relatorios.grafico_acerto(acerto)),
        ("Resumo do acerto", resumo_acerto),
        ("Qualidade das previsões (todas as ações x datas)", qualidade),
        ("Parâmetros", {k: str(v) for k, v in parametros.items()}),
    ], titulo="Seleção de ativos com LightGBM + regimes de Markov")
    relatorios.heatmap_correlacao(precos[dados.universo + list(dados.benchmarks.columns)],
                                  cfg.pasta_saida / "heatmap_correlacao.html")
    return m_total


def executar(cfg: Config, retomar: bool = True, ultimas: int | None = None, recomendar: bool = True) -> None:
    inicio = time.time()
    log.info("início: %s", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    dados = carregar_dados(cfg)
    params0 = parametros_iniciais(dados, cfg)
    res = executar_backtest(dados, params0, cfg, retomar=retomar, ultimas=ultimas)
    if res.vazio:
        log.error("o backtest não gerou resultados")
        return
    m = gerar_relatorio(res, dados, cfg)
    for k, v in m.items():
        log.info("%-28s %s", k, f"{v:.2%}" if "Sharpe" not in k and k != "Períodos" else f"{v:.2f}")

    if recomendar:
        anterior = None
        if not res.posicoes.empty:
            ultima = res.posicoes["data_rebalance"].max()
            anterior = res.posicoes.loc[res.posicoes["data_rebalance"] == ultima, "ticker"].tolist()
        tabela = gerar_proxima_carteira(dados, res.parametros_finais or params0, cfg, carteira_anterior=anterior)
        salvar_recomendacao(tabela, cfg.pasta_saida / "proxima_carteira.csv")
    log.info("fim: %.1f min", (time.time() - inicio) / 60)
