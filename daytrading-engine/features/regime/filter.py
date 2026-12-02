"""RegimeFilter — adapta `HMMRegimeDetector` para uso como gate de entradas.

Política simples por enquanto:
- `"low_vol_only"`: opera só quando o estado atual é o de menor `mean_vol`.
- `"any"`: passa qualquer estado (útil quando se quer apenas log do regime).
- Durante warmup do HMM (estado None) → NÃO opera (default seguro: melhor
  perder uma entrada do que entrar sem informação de regime).

A estratégia chama `can_trade(ticker)` antes de emitir signal de entrada.
FLAT (saída) NÃO consulta o filtro — fechar é sempre permitido.
"""
from __future__ import annotations

from dataclasses import dataclass

from features.regime.hmm import HMMRegimeDetector


@dataclass
class RegimeFilter:
    detector: HMMRegimeDetector
    mode: str = "low_vol_only"

    def __post_init__(self) -> None:
        if self.mode not in ("low_vol_only", "any"):
            raise ValueError(f"mode {self.mode!r} desconhecido")

    def can_trade(self, ticker: str) -> bool:
        state = self.detector.current_state(ticker)
        if state is None:
            return False   # warmup
        if self.mode == "any":
            return True
        # low_vol_only
        target = self.detector.low_vol_state(ticker)
        return target is not None and state == target

    def current_state(self, ticker: str) -> int | None:
        return self.detector.current_state(ticker)
