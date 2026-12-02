"""Treino do LightGBM em janela deslizante e previsão da probabilidade de alta."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from .config import ModeloCfg

log = logging.getLogger(__name__)

PROB_NEUTRA = 0.5


def montar_parametros(cfg: ModeloCfg, params: dict[str, Any]) -> dict[str, Any]:
    """Parâmetros fixos do config, sobrescritos pelos otimizados/carregados."""
    return {**cfg.parametros_fixos, **params}


def prever_probabilidade(base: pd.DataFrame, data: pd.Timestamp, params: dict[str, Any], cfg: ModeloCfg) -> float:
    """Treina nas `janela_treino` linhas anteriores a `data` e devolve P(alta) em `data`.

    Retorna 0.5 (neutro) quando não há dados suficientes, como no script original.
    """
    idx = base.index.get_loc(data)
    treino = base.iloc[max(0, idx - cfg.janela_treino):idx]
    treino = treino[treino["target"].notna()]          # só filtra no modo rotulo_sem_futuro=descartar
    X_treino, y_treino = treino.drop(columns="target"), treino["target"].astype(int)
    if X_treino.empty or y_treino.empty:
        return PROB_NEUTRA
    X_prev = base.drop(columns="target").iloc[[idx]]
    if X_prev.isna().any().any() or len(X_treino) < 30:
        return PROB_NEUTRA

    try:
        X_tr, X_val, y_tr, y_val = train_test_split(X_treino, y_treino, test_size=cfg.fracao_validacao, shuffle=False)
        if X_val.empty:
            raise ValueError("validação vazia")
    except ValueError:
        X_tr, y_tr, X_val, y_val = X_treino, y_treino, None, None

    try:
        modelo = lgb.LGBMClassifier(**montar_parametros(cfg, params))
        if X_val is not None:
            modelo.fit(X_tr, y_tr, eval_set=[(X_val, y_val)],
                       callbacks=[lgb.early_stopping(stopping_rounds=cfg.early_stopping, verbose=False)])
        else:
            modelo.fit(X_tr, y_tr)
        prob = modelo.predict_proba(X_prev)[0][1]
    except ValueError:            # ex.: uma única classe no treino
        return PROB_NEUTRA
    except Exception as e:        # erro inesperado do LightGBM: neutro, mas registrado
        log.warning("falha no treino/previsão em %s: %s", data, e)
        return PROB_NEUTRA
    return PROB_NEUTRA if np.isnan(prob) else float(prob)


# ---------------------------------------------------------------------------
# Persistência dos hiperparâmetros (formato parameter,value - compatível com o original)
# ---------------------------------------------------------------------------
def _converter_valor(valor: Any) -> Any:
    texto = str(valor)
    for conv in (int, float):
        try:
            return conv(texto)
        except ValueError:
            pass
    if texto.lower() in {"true", "false"}:
        return texto.lower() == "true"
    return texto


def ler_parametros(caminho: Path) -> dict[str, Any] | None:
    if not caminho.exists():
        return None
    try:
        df = pd.read_csv(caminho)
        return {str(r["parameter"]): _converter_valor(r["value"]) for _, r in df.iterrows()}
    except (OSError, KeyError, pd.errors.ParserError) as e:
        log.error("falha ao ler %s: %s", caminho, e)
        return None


def salvar_parametros(params: dict[str, Any], caminho: Path) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(list(params.items()), columns=["parameter", "value"]).to_csv(caminho, index=False)
    log.info("parâmetros salvos em %s", caminho)
