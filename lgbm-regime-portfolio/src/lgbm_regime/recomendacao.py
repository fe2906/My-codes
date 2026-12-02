"""Recomendação da próxima carteira a partir dos dados mais recentes."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd

from .backtest import calcular_probabilidades
from .carteira import calcular_pesos, montar_carteira
from .config import Config
from .dados import DadosMercado

log = logging.getLogger(__name__)


def gerar_proxima_carteira(dados: DadosMercado, params: dict[str, Any], cfg: Config,
                           carteira_anterior: list[str] | None = None,
                           data_previsao: pd.Timestamp | None = None) -> pd.DataFrame:
    """Carteira recomendada com base nos dados até `data_previsao` (padrão: penúltima data do arquivo,
    porque a última linha costuma estar incompleta). Colunas: ticker, probabilidade, peso, mudanca."""
    indice = dados.precos.index
    if data_previsao is None:
        data_previsao = indice[-2]
    else:
        data_previsao = indice[indice <= pd.to_datetime(data_previsao)][-1]
    if indice.get_loc(data_previsao) < cfg.modelo.janela_treino:
        raise ValueError(f"{data_previsao.date()} não tem {cfg.modelo.janela_treino} pregões de histórico")

    rec = cfg.recomendacao
    probs = calcular_probabilidades(dados, data_previsao, params, cfg, tratamento_nan=rec.tratamento_nan)
    regime = dados.precos.get(cfg.dados.benchmark_regime)
    ativos = montar_carteira(probs, dados.precos, regime, data_previsao, rec.prob_minima,
                             aplicar_filtro=rec.aplicar_filtro_correlacao, cfg=cfg.carteira)
    pesos = calcular_pesos(ativos, cfg.carteira.peso_maximo)

    anterior = set(carteira_anterior or [])
    tabela = pd.DataFrame({
        "ticker": ativos,
        "probabilidade": [probs[a] for a in ativos],
        "peso": [pesos[a] for a in ativos],
        "mudanca": ["permanece" if a in anterior else "entra" for a in ativos],
    })
    saidas = sorted(anterior - set(ativos))
    if saidas:
        tabela = pd.concat([tabela, pd.DataFrame({"ticker": saidas, "probabilidade": [probs.get(a) for a in saidas],
                                                  "peso": 0.0, "mudanca": "sai"})], ignore_index=True)
    tabela.attrs["data_previsao"] = data_previsao
    log.info("próxima carteira (dados até %s): %s", data_previsao.date(), ", ".join(ativos) or "vazia")
    return tabela


def salvar_recomendacao(tabela: pd.DataFrame, caminho: Path) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tabela.to_csv(caminho, index=False)
    log.info("recomendação salva em %s", caminho)
