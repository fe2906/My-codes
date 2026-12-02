"""MetaFeatureExtractor — vetoriza um `Signal` em features numéricas.

Inclui sempre:
- `confidence` da estratégia primária.
- `signal_direction` (+1 LONG / -1 SHORT / 0 FLAT).

Plus N chaves específicas extraídas de `signal.features_triggered` (e.g.
`obi`, `vpin`, `z`, `half_life`, `regime_state`). A ordem das chaves é
preservada — o vetor produzido é determinístico e compatível entre treino
e inferência (desde que a mesma instância do extractor seja usada).
"""
from __future__ import annotations

import math

import numpy as np

from strategies.base import Signal, SignalType


class MetaFeatureExtractor:
    def __init__(self, feature_keys: list[str]) -> None:
        self._keys = list(feature_keys)

    @property
    def feature_keys(self) -> list[str]:
        return list(self._keys)

    @property
    def feature_names(self) -> list[str]:
        return ["confidence", "signal_direction"] + self._keys

    @property
    def n_features(self) -> int:
        return len(self._keys) + 2

    def extract(self, signal: Signal) -> np.ndarray:
        out = np.zeros(self.n_features, dtype=float)
        out[0] = float(signal.confidence)
        if signal.signal is SignalType.LONG:
            out[1] = 1.0
        elif signal.signal is SignalType.SHORT:
            out[1] = -1.0
        else:
            out[1] = 0.0
        for i, k in enumerate(self._keys):
            v = signal.features_triggered.get(k)
            out[i + 2] = _safe_float(v)
        return out


def _safe_float(v) -> float:
    if v is None:
        return 0.0
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(f) or math.isinf(f):
        return 0.0
    return f
