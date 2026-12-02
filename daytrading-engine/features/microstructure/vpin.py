"""VPIN — Volume-synchronized Probability of INformed trading.

Easley, López de Prado, O'Hara (2012). Algoritmo:

1. Sequencializa ticks em buckets de volume V (cada bucket fecha quando
   volume cumulativo >= V).
2. Para cada bucket fechado, dp = preço_close - preço_open.
3. Bulk Volume Classification: buy_pct = Φ(dp / σ_dp), onde σ_dp é desvio
   padrão dos últimos `sigma_window` dp's e Φ é a CDF normal padrão.
4. order_imbalance_τ = |2·buy_pct - 1|.
5. VPIN = média móvel dos últimos `window_buckets` order_imbalance.

Range [0, 1]. Próximo de 1 = fluxo tóxico (provável informed trading).
Para day-trade: VPIN alto sugere stand aside.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from data.ingestion.types import Tick


@dataclass
class _State:
    sigma_window: int
    n_window: int
    bucket_open_price: float | None = None
    bucket_volume_so_far: int = 0
    last_price: float | None = None
    dp_window: deque = field(init=False)
    imbalance_window: deque = field(init=False)

    def __post_init__(self) -> None:
        self.dp_window = deque(maxlen=self.sigma_window)
        self.imbalance_window = deque(maxlen=self.n_window)


class VPIN:
    def __init__(
        self,
        bucket_volume: int,
        window_buckets: int = 50,
        sigma_window: int = 50,
    ) -> None:
        if bucket_volume <= 0:
            raise ValueError("bucket_volume deve ser positivo")
        if window_buckets <= 0:
            raise ValueError("window_buckets deve ser positivo")
        if sigma_window <= 0:
            raise ValueError("sigma_window deve ser positivo")
        self._V = int(bucket_volume)
        self._N = int(window_buckets)
        self._sigma_window = int(sigma_window)
        self._states: dict[str, _State] = {}

    def _state(self, ticker: str) -> _State:
        s = self._states.get(ticker)
        if s is None:
            s = _State(sigma_window=self._sigma_window, n_window=self._N)
            self._states[ticker] = s
        return s

    def update_tick(self, tick: Tick) -> float | None:
        s = self._state(tick.ticker)
        # ticks sem volume (quote-only) só atualizam preço de referência.
        if tick.size <= 0:
            s.last_price = tick.price
            return self.value(tick.ticker)

        if s.bucket_open_price is None:
            s.bucket_open_price = tick.price

        s.last_price = tick.price
        s.bucket_volume_so_far += int(tick.size)

        while s.bucket_volume_so_far >= self._V:
            close_price = tick.price
            assert s.bucket_open_price is not None
            dp = close_price - s.bucket_open_price
            s.dp_window.append(dp)

            sigma = self._stdev(s.dp_window)
            if sigma > 0.0:
                z = dp / sigma
                buy_pct = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
            else:
                # sem histórico de variância ainda → 50/50, imbalance neutro.
                buy_pct = 0.5

            s.imbalance_window.append(abs(2.0 * buy_pct - 1.0))

            s.bucket_volume_so_far -= self._V
            s.bucket_open_price = tick.price  # novo bucket começa aqui

        return self.value(tick.ticker)

    def value(self, ticker: str) -> float | None:
        s = self._states.get(ticker)
        if s is None or len(s.imbalance_window) < self._N:
            return None
        return sum(s.imbalance_window) / len(s.imbalance_window)

    def reset(self, ticker: str | None = None) -> None:
        if ticker is None:
            self._states.clear()
        else:
            self._states.pop(ticker, None)

    @staticmethod
    def _stdev(values) -> float:
        n = len(values)
        if n < 2:
            return 0.0
        mean = sum(values) / n
        var = sum((x - mean) ** 2 for x in values) / n
        return math.sqrt(var)
