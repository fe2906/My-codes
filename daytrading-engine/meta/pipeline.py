"""MetaPipeline — encapsula model + extractor + threshold para uso em runtime.

Inferência:
    pipeline.predict_proba(signal) -> float em [0, 1]
    pipeline.should_execute(signal) -> bool (prob >= threshold)

Persistência: salva em **diretório**, não arquivo único:
- `model.json` — XGBoost serializado em JSON nativo (portável entre versões).
- `meta.json` — feature_keys, threshold, model_class.

Carregar com `MetaPipeline.load(dir_path)`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from meta.feature_extractor import MetaFeatureExtractor
from meta.model import MetaModel, XGBoostMetaModel
from strategies.base import Signal


@dataclass
class MetaPipeline:
    model: MetaModel
    extractor: MetaFeatureExtractor
    threshold: float = 0.5

    def predict_proba(self, signal: Signal) -> float:
        x = self.extractor.extract(signal).reshape(1, -1)
        return float(self.model.predict_proba(x)[0])

    def should_execute(self, signal: Signal) -> bool:
        return self.predict_proba(signal) >= self.threshold

    def save(self, dir_path: Path) -> None:
        dir_path = Path(dir_path)
        dir_path.mkdir(parents=True, exist_ok=True)
        if not isinstance(self.model, XGBoostMetaModel):
            raise NotImplementedError(
                "save() suporta apenas XGBoostMetaModel atualmente; "
                "outros modelos precisam de serializador próprio."
            )
        if not self.model.is_fitted:
            raise RuntimeError("Modelo não foi treinado — fit() antes de salvar")
        # XGBoost JSON nativo.
        self.model._model.save_model(str(dir_path / "model.json"))  # noqa: SLF001
        meta = {
            "model_class": "XGBoostMetaModel",
            "feature_keys": self.extractor.feature_keys,
            "threshold": float(self.threshold),
        }
        (dir_path / "meta.json").write_text(json.dumps(meta, indent=2),
                                            encoding="utf-8")

    @classmethod
    def load(cls, dir_path: Path) -> "MetaPipeline":
        dir_path = Path(dir_path)
        meta = json.loads((dir_path / "meta.json").read_text(encoding="utf-8"))
        if meta["model_class"] != "XGBoostMetaModel":
            raise ValueError(f"model_class desconhecido: {meta['model_class']!r}")
        extractor = MetaFeatureExtractor(feature_keys=meta["feature_keys"])
        model = XGBoostMetaModel()
        model._model.load_model(str(dir_path / "model.json"))  # noqa: SLF001
        model._fitted = True  # noqa: SLF001
        return cls(model=model, extractor=extractor,
                   threshold=float(meta["threshold"]))
