"""XGBoostMetaModel: API básica + treino sintético."""
from __future__ import annotations

import numpy as np
import pytest

xgboost = pytest.importorskip("xgboost")

from meta.model import XGBoostMetaModel  # noqa: E402


def test_predict_before_fit_raises():
    m = XGBoostMetaModel()
    with pytest.raises(RuntimeError):
        m.predict_proba(np.zeros((1, 3)))


def test_fit_rejects_constant_target():
    m = XGBoostMetaModel()
    X = np.random.rand(20, 3)
    y = np.zeros(20, dtype=int)  # só uma classe
    with pytest.raises(ValueError):
        m.fit(X, y)


def test_fit_rejects_wrong_shapes():
    m = XGBoostMetaModel()
    with pytest.raises(ValueError):
        m.fit(np.zeros(10), np.zeros(10))    # X 1D
    X = np.zeros((10, 3))
    with pytest.raises(ValueError):
        m.fit(X, np.zeros(5))                 # mismatch


def test_fit_then_predict_proba_in_unit_range():
    rng = np.random.RandomState(42)
    X = rng.rand(50, 4)
    y = (X[:, 0] > 0.5).astype(int)
    m = XGBoostMetaModel(n_estimators=20, max_depth=2)
    m.fit(X, y)
    p = m.predict_proba(X)
    assert p.shape == (50,)
    assert np.all((p >= 0.0) & (p <= 1.0))


def test_separable_data_yields_high_accuracy():
    """Dataset linearmente separável: o modelo deve atingir alta acurácia."""
    rng = np.random.RandomState(0)
    pos = rng.normal(loc=2.0, scale=0.3, size=(60, 2))
    neg = rng.normal(loc=-2.0, scale=0.3, size=(60, 2))
    X = np.vstack([pos, neg])
    y = np.array([1] * 60 + [0] * 60)
    m = XGBoostMetaModel(n_estimators=40, max_depth=3)
    m.fit(X, y)
    p = m.predict_proba(X)
    pred = (p >= 0.5).astype(int)
    acc = (pred == y).mean()
    assert acc > 0.95, f"acurácia esperada > 0.95, deu {acc}"


def test_is_fitted_flag():
    m = XGBoostMetaModel()
    assert m.is_fitted is False
    rng = np.random.RandomState(1)
    m.fit(rng.rand(20, 3), (rng.rand(20) > 0.5).astype(int))
    assert m.is_fitted is True


def test_feature_importances_after_fit():
    rng = np.random.RandomState(2)
    X = rng.rand(40, 3)
    y = (X[:, 0] > 0.5).astype(int)
    m = XGBoostMetaModel(n_estimators=10, max_depth=2)
    assert m.feature_importances_ is None
    m.fit(X, y)
    fi = m.feature_importances_
    assert fi is not None and fi.shape == (3,)
    # Coluna 0 é a relevante; deveria dominar.
    assert fi[0] > fi[1] and fi[0] > fi[2]
