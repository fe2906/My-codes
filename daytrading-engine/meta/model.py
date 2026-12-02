"""Meta-modelo (López de Prado): classificador binário que filtra signals
da estratégia primária. Treinado em (features no instante do signal,
label do triple-barrier).

A pergunta que o modelo responde: "vale a pena executar este signal?"

Dois rótulos no triple-barrier (+1, -1, 0) viram alvo binário:
- y = 1 se label > 0 (TP atingido = trade vencedor).
- y = 0 caso contrário (SL ou vertical sem ganho).

O modelo retorna `predict_proba` ∈ [0, 1] — probabilidade do trade ganhar.
O dispatcher do runner usa um threshold (parametrizável) para decidir
executar ou descartar o signal.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import numpy as np


class MetaModel(ABC):
    @abstractmethod
    def fit(self, X: np.ndarray, y: np.ndarray) -> None: ...

    @abstractmethod
    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        """Retorna shape (n,) com probabilidade da classe positiva."""

    @property
    @abstractmethod
    def is_fitted(self) -> bool: ...


class XGBoostMetaModel(MetaModel):
    """Wrapper sobre `xgboost.XGBClassifier` com defaults sensatos para
    datasets pequenos (típicos de day-trade num único símbolo)."""

    def __init__(
        self,
        *,
        n_estimators: int = 200,
        max_depth: int = 4,
        learning_rate: float = 0.05,
        subsample: float = 0.8,
        colsample_bytree: float = 0.8,
        random_state: int = 42,
        **xgb_kwargs: Any,
    ) -> None:
        # Import dentro do construtor: keeps top-level import barato em
        # ambientes que não usam xgboost.
        from xgboost import XGBClassifier  # noqa: PLC0415

        self._model = XGBClassifier(
            n_estimators=n_estimators,
            max_depth=max_depth,
            learning_rate=learning_rate,
            subsample=subsample,
            colsample_bytree=colsample_bytree,
            random_state=random_state,
            objective="binary:logistic",
            eval_metric="logloss",
            **xgb_kwargs,
        )
        self._fitted = False

    def fit(self, X: np.ndarray, y: np.ndarray) -> None:
        if X.ndim != 2:
            raise ValueError("X deve ser 2D (n_samples, n_features)")
        if y.ndim != 1 or len(y) != len(X):
            raise ValueError("y deve ser 1D com mesmo n de linhas que X")
        if len(np.unique(y)) < 2:
            raise ValueError(
                "y precisa ter ao menos duas classes — modelo não treina "
                "em dataset constante"
            )
        self._model.fit(X, y)
        self._fitted = True

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        if not self._fitted:
            raise RuntimeError("Modelo não treinado — chame fit() antes")
        if X.ndim != 2:
            raise ValueError("X deve ser 2D (n_samples, n_features)")
        # XGBClassifier retorna shape (n, 2); pegamos coluna 1 (positiva).
        return self._model.predict_proba(X)[:, 1]

    @property
    def is_fitted(self) -> bool:
        return self._fitted

    @property
    def feature_importances_(self) -> np.ndarray | None:
        if not self._fitted:
            return None
        return self._model.feature_importances_
