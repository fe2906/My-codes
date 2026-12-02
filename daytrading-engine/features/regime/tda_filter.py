"""TDAChangePointFilter — gate para uso em strategies, espelho do RegimeFilter.

Bloqueia entradas quando o `TDARegimeDetector` reporta z-score do score
de persistência acima do threshold (mudança topológica recente).

Durante warmup (estado None) → NÃO opera (mesmo padrão do RegimeFilter).
"""
from __future__ import annotations

from dataclasses import dataclass

from features.tda.change_point import TDARegimeDetector


@dataclass
class TDAChangePointFilter:
    detector: TDARegimeDetector
    z_threshold: float = 2.0    # |z| acima disso → bloqueia entrada

    def __post_init__(self) -> None:
        if self.z_threshold <= 0:
            raise ValueError("z_threshold deve ser positivo")

    def can_trade(self, ticker: str) -> bool:
        state = self.detector.current_state(ticker)
        if state is None:
            return False    # warmup
        return abs(state.z_score) < self.z_threshold
