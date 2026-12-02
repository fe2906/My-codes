"""TDA Regime / Change-Point detector via persistent homology.

Estratégia 4 do briefing — usado como **early warning de mudança de regime**,
não como gerador de entrada. Não emite signals de trade; expõe um score
contínuo que outras estratégias/filtros consultam.

Algoritmo (Takens embedding + ripser):
1. Mantém janela rolling de log-retornos por ticker.
2. Constrói "sliding window embedding" (vetores de dimensão `dim`,
   stride `tau`) — uma nuvem de pontos no R^dim.
3. Calcula persistence diagram H1 (ciclos de dimensão 1) via ripser.
4. Score = soma das persistências (max - min) dos H1 features. Picos
   indicam topologia rica → possível mudança de regime.
5. Pra detectar *mudança*, comparamos o score atual com a média rolling
   anterior; um z-score grande sinaliza change-point.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
import math

import numpy as np

from data.ingestion.types import Bar


@dataclass
class TDAState:
    score: float                # persistência total H1 atual
    z_score: float              # z do score corrente vs janela histórica
    n_samples: int              # tamanho da nuvem de pontos


class TDARegimeDetector:
    def __init__(
        self,
        *,
        window_size: int = 80,
        embedding_dim: int = 4,
        embedding_tau: int = 1,
        history_size: int = 50,
        warmup_returns: int | None = None,
    ) -> None:
        if window_size < embedding_dim + 2:
            raise ValueError(
                f"window_size ({window_size}) precisa ser >= embedding_dim + 2"
            )
        if embedding_dim < 2:
            raise ValueError("embedding_dim deve ser >= 2")
        if embedding_tau < 1:
            raise ValueError("embedding_tau deve ser >= 1")

        self._window = int(window_size)
        self._dim = int(embedding_dim)
        self._tau = int(embedding_tau)
        self._history = int(history_size)
        self._warmup = int(warmup_returns) if warmup_returns else self._window

        self._closes: dict[str, list[float]] = defaultdict(list)
        self._returns: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=self._window)
        )
        self._score_history: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=self._history)
        )
        self._last_state: dict[str, TDAState] = {}

    @property
    def window_size(self) -> int:
        return self._window

    def update(self, bar: Bar) -> TDAState | None:
        ticker = bar.ticker
        closes = self._closes[ticker]
        closes.append(float(bar.close))
        if len(closes) < 2 or closes[-2] <= 0:
            return None
        ret = math.log(closes[-1] / closes[-2])
        self._returns[ticker].append(ret)

        if len(self._returns[ticker]) < self._warmup:
            return None
        score = self._compute_persistence_score(list(self._returns[ticker]))
        if score is None:
            return None

        history = self._score_history[ticker]
        if len(history) >= 5:
            mean = sum(history) / len(history)
            var = sum((x - mean) ** 2 for x in history) / len(history)
            std = math.sqrt(var) if var > 0 else 0.0
            z = (score - mean) / std if std > 0 else 0.0
        else:
            z = 0.0
        history.append(score)

        state = TDAState(
            score=float(score), z_score=float(z),
            n_samples=len(self._returns[ticker]),
        )
        self._last_state[ticker] = state
        return state

    def current_state(self, ticker: str) -> TDAState | None:
        return self._last_state.get(ticker)

    def reset(self, ticker: str | None = None) -> None:
        if ticker is None:
            self._closes.clear()
            self._returns.clear()
            self._score_history.clear()
            self._last_state.clear()
            return
        for d in (self._closes, self._returns, self._score_history,
                  self._last_state):
            d.pop(ticker, None)

    # ---------- internos ----------
    def _embedding(self, returns: list[float]) -> np.ndarray:
        """Sliding window embedding (Takens). Retorna pontos no R^dim."""
        n = len(returns)
        m = self._dim * self._tau
        if n < m:
            return np.zeros((0, self._dim))
        rows = n - m + 1
        out = np.empty((rows, self._dim), dtype=float)
        for i in range(rows):
            out[i] = [returns[i + j * self._tau] for j in range(self._dim)]
        return out

    def _compute_persistence_score(self, returns: list[float]) -> float | None:
        from ripser import ripser   # noqa: PLC0415

        cloud = self._embedding(returns)
        if len(cloud) < self._dim + 2:
            return None
        try:
            result = ripser(cloud, maxdim=1)
        except Exception:
            return None
        # Pega persistências H1 (loops). Score = soma (death - birth).
        h1 = result["dgms"][1]
        if len(h1) == 0:
            return 0.0
        finite = h1[np.isfinite(h1[:, 1])]
        if len(finite) == 0:
            return 0.0
        return float(np.sum(finite[:, 1] - finite[:, 0]))
