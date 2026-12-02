"""Otimização de hiperparâmetros com Optuna (AUC médio em validação cruzada temporal)."""
from __future__ import annotations

import logging
from typing import Any

import lightgbm as lgb
import numpy as np
import optuna
import pandas as pd
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import TimeSeriesSplit

from .config import Config
from .features import montar_base_ml
from .modelo import montar_parametros

log = logging.getLogger(__name__)


def sugerir_parametros(trial: optuna.Trial, espaco: dict[str, list]) -> dict[str, Any]:
    """Traduz o `espaco_busca` do config ([min, max, escala]) em sugestões do Optuna."""
    params = {}
    for nome, (minimo, maximo, escala) in espaco.items():
        if escala == "int":
            params[nome] = trial.suggest_int(nome, int(minimo), int(maximo))
        elif escala == "log":
            params[nome] = trial.suggest_float(nome, float(minimo), float(maximo), log=True)
        else:
            params[nome] = trial.suggest_float(nome, float(minimo), float(maximo))
    return params


def auc_validacao_cruzada(params: dict[str, Any], precos: pd.DataFrame, benchmarks: pd.DataFrame,
                          ativos: list[str], cfg: Config) -> float:
    """AUC médio entre ativos; em cada ativo, média dos folds de um TimeSeriesSplit."""
    m = cfg.modelo
    tscv = TimeSeriesSplit(n_splits=cfg.otimizacao.folds)
    aucs_ativos = []
    for ativo in ativos:
        try:
            preco = precos[ativo]
            if preco.empty or preco.isna().all():
                continue
            base = montar_base_ml(preco, benchmarks.reindex(preco.index).ffill(), cfg.features, m,
                                  eh_taxa=ativo in cfg.dados.ativos_taxa)
            if base.empty:
                continue
            base = base.dropna(subset=["target"])
            if len(base) < m.min_amostras * (tscv.n_splits + 1):
                continue
            X, y = base.drop(columns="target"), base["target"].astype(int)
            aucs_folds = []
            for idx_tr, idx_val in tscv.split(X):
                X_tr, X_val, y_tr, y_val = X.iloc[idx_tr], X.iloc[idx_val], y.iloc[idx_tr], y.iloc[idx_val]
                corte = int(len(X_tr) * (1 - m.fracao_validacao))     # early stopping no fim do treino
                modelo = lgb.LGBMClassifier(**montar_parametros(m, params))
                if 0 < corte < len(X_tr):
                    modelo.fit(X_tr.iloc[:corte], y_tr.iloc[:corte], eval_set=[(X_tr.iloc[corte:], y_tr.iloc[corte:])],
                               callbacks=[lgb.early_stopping(stopping_rounds=m.early_stopping, verbose=False)])
                else:
                    modelo.fit(X_tr, y_tr)
                aucs_folds.append(roc_auc_score(y_val, modelo.predict_proba(X_val)[:, 1])
                                  if y_val.nunique() > 1 else 0.5)
            if aucs_folds:
                aucs_ativos.append(np.mean(aucs_folds))
        except Exception as e:  # um ativo problemático não derruba o trial
            log.warning("otimização: %s ignorado no trial (%s)", ativo, e)
            aucs_ativos.append(0.5)
    return float(np.mean(aucs_ativos)) if aucs_ativos else 0.5


def otimizar_hiperparametros(precos: pd.DataFrame, benchmarks: pd.DataFrame, ativos: list[str],
                             cfg: Config, n_trials: int | None = None) -> dict[str, Any]:
    """Roda o estudo Optuna e devolve os melhores parâmetros já combinados com os fixos ({} se falhar)."""
    n_trials = n_trials or cfg.otimizacao.trials
    if not ativos:
        log.error("otimização: lista de ativos vazia")
        return {}
    log.info("otimização Optuna: %d trials, %d ativos, %s a %s", n_trials, len(ativos),
             precos.index.min().date(), precos.index.max().date())
    sampler = optuna.samplers.TPESampler(seed=cfg.otimizacao.seed) if cfg.otimizacao.seed is not None else None
    estudo = optuna.create_study(direction="maximize", sampler=sampler)
    try:
        estudo.optimize(lambda t: auc_validacao_cruzada(sugerir_parametros(t, cfg.otimizacao.espaco_busca),
                                                        precos, benchmarks, ativos, cfg),
                        n_trials=n_trials, show_progress_bar=False)
    except Exception as e:
        log.error("otimização interrompida: %s", e)
    concluidos = [t for t in estudo.trials if t.state == optuna.trial.TrialState.COMPLETE]
    if not concluidos:
        return {}
    log.info("melhor trial %d: AUC médio %.4f", estudo.best_trial.number, estudo.best_value)
    return montar_parametros(cfg.modelo, estudo.best_params)
