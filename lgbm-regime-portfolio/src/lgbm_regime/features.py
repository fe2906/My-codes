"""Features técnicas, rótulos e montagem da base de treino de cada ativo."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import FeaturesCfg, ModeloCfg


def variacao_pct(obj: pd.Series | pd.DataFrame, periodos: int = 1) -> pd.Series | pd.DataFrame:
    """Variação percentual com a semântica padrão do pandas 2.x (buracos preenchidos com o último preço).

    Explícito para que o resultado não mude quando o padrão do pandas mudar (pandas 3 deixa de preencher).
    """
    return obj.ffill().pct_change(periods=periodos, fill_method=None)


def gerar_features(preco: pd.Series, benchmarks: pd.DataFrame, cfg: FeaturesCfg, eh_taxa: bool = False) -> pd.DataFrame:
    """Retornos, volatilidades, momentum e correlações móveis com os benchmarks.

    `eh_taxa`: para taxas (DI, Treasuries) a variação é em diferença, não em percentual.
    A ordem das colunas é fixa: o LightGBM amostra features por posição (feature_fraction).
    """
    feat = pd.DataFrame(index=preco.index)
    if preco.empty or preco.isna().all() or benchmarks.empty:
        return feat
    bench = benchmarks.reindex(preco.index).ffill()

    if eh_taxa:
        var_1d, var_5d = preco.diff(1), preco.diff(5)
    else:
        var_1d, var_5d = variacao_pct(preco, 1), variacao_pct(preco, 5)

    feat["ret_1d"] = var_1d
    feat["ret_5d"] = var_5d
    feat["vol_5d"] = var_1d.rolling(5, min_periods=3).std()
    feat["vol_20d"] = var_1d.rolling(20, min_periods=10).std()
    feat["momentum_5d"] = preco - preco.shift(5)
    feat["momentum_20d"] = preco - preco.shift(20)

    janela = cfg.janela_correlacao
    for nome, serie_cfg in cfg.correlacoes.items():
        if serie_cfg.coluna not in bench.columns or bench[serie_cfg.coluna].isna().all():
            continue
        serie = bench[serie_cfg.coluna]
        mov = serie.diff() if serie_cfg.tipo == "diferenca" else variacao_pct(serie)
        feat[nome] = var_1d.rolling(janela, min_periods=janela // 2).corr(mov)

    return feat.replace([np.inf, -np.inf], np.nan)


def gerar_rotulos(preco: pd.Series, horizonte: int, retorno_alvo: float, descartar_sem_futuro: bool) -> pd.Series:
    """Rótulo binário: 1 se o retorno nos próximos `horizonte` dias supera `retorno_alvo`.

    Sem preço futuro (fim da série ou ativo sem cotação): NaN se `descartar_sem_futuro`, senão 0
    (comportamento do script original, que contaminava as últimas linhas do treino com rótulo 0).
    """
    futuro = preco.shift(-horizonte) / preco - 1
    rotulo = (futuro > retorno_alvo).astype(int)
    if descartar_sem_futuro:
        rotulo = rotulo.astype(float).where(futuro.notna())
    rotulo.name = "target"
    return rotulo


def montar_base_ml(preco: pd.Series, benchmarks: pd.DataFrame, cfg_feat: FeaturesCfg, cfg_mod: ModeloCfg,
                   eh_taxa: bool = False, tratamento_nan: str | None = None) -> pd.DataFrame:
    """Features + coluna `target` para um ativo. Vazio se não houver features.

    tratamento_nan:
      - "zerar": NaN das features vira 0, inclusive em datas sem preço (backtest do original);
      - "descartar_linhas": remove qualquer linha com NaN (recomendação do original);
      - "so_com_preco": usa só datas com preço e zera o NaN restante (início das janelas móveis).
    """
    tratamento = tratamento_nan or cfg_mod.tratamento_nan
    X = gerar_features(preco, benchmarks, cfg_feat, eh_taxa=eh_taxa)
    if X.empty:
        return pd.DataFrame()
    y = gerar_rotulos(preco, cfg_mod.horizonte, cfg_mod.retorno_alvo,
                      descartar_sem_futuro=cfg_mod.rotulo_sem_futuro == "descartar")

    # Rótulo desconhecido (NaN) fica na base: a linha da data de previsão precisa existir;
    # quem filtra os rótulos NaN é o treino (modelo.prever_probabilidade).
    if tratamento == "zerar":
        return X.fillna(0).join(y, how="inner")
    if tratamento == "descartar_linhas":
        base = X.copy()
        base["target"] = y
        return base.dropna(subset=list(X.columns))
    # so_com_preco
    return X.loc[preco.notna()].fillna(0).join(y, how="inner")
