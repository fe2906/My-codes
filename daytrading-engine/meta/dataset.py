"""Constrói (X, y) para treino do meta-modelo a partir de signals históricos.

Pipeline:
1. Triple-barrier rotula cada signal com {-1, 0, +1}.
2. Binarização: y = 1 se label > 0 (TP atingido), 0 caso contrário.
3. Features extraídas pelo `MetaFeatureExtractor`.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from data.ingestion.types import Bar
from meta.feature_extractor import MetaFeatureExtractor
from meta.triple_barrier import LabeledSignal, TripleBarrierLabeler
from strategies.base import Signal


@dataclass(frozen=True)
class TrainingDataset:
    X: np.ndarray
    y: np.ndarray
    labeled: list[LabeledSignal]
    feature_names: list[str]


def build_training_dataset(
    signals: list[Signal],
    bars_by_ticker: dict[str, list[Bar]],
    extractor: MetaFeatureExtractor,
    labeler: TripleBarrierLabeler,
) -> TrainingDataset:
    labeled = labeler.label(signals, bars_by_ticker)
    if not labeled:
        return TrainingDataset(
            X=np.zeros((0, extractor.n_features)),
            y=np.zeros(0, dtype=int),
            labeled=[],
            feature_names=extractor.feature_names,
        )
    X = np.vstack([extractor.extract(item.signal) for item in labeled])
    y = np.array([1 if item.label > 0 else 0 for item in labeled], dtype=int)
    return TrainingDataset(
        X=X, y=y, labeled=list(labeled),
        feature_names=extractor.feature_names,
    )
