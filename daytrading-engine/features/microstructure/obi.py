"""Order Book Imbalance — pressão direcional no top of book.

OBI = (BidVol - AskVol) / (BidVol + AskVol)  ∈ [-1, +1]

Positivo = pressão compradora, negativo = vendedora. EMA opcional reduz
o ruído alto-frequência sem deslocar muito o sinal.
"""
from __future__ import annotations

from data.ingestion.types import TopOfBook


class OrderBookImbalance:
    def __init__(self, ema_alpha: float | None = None) -> None:
        if ema_alpha is not None and not (0.0 < ema_alpha <= 1.0):
            raise ValueError("ema_alpha deve estar em (0, 1] ou None")
        self._alpha = ema_alpha
        self._values: dict[str, float] = {}

    def update(self, tob: TopOfBook) -> float | None:
        if tob.bid_size is None or tob.ask_size is None:
            return None
        total = tob.bid_size + tob.ask_size
        if total <= 0:
            return None
        raw = (tob.bid_size - tob.ask_size) / total
        if self._alpha is None or tob.ticker not in self._values:
            self._values[tob.ticker] = raw
        else:
            prev = self._values[tob.ticker]
            self._values[tob.ticker] = self._alpha * raw + (1.0 - self._alpha) * prev
        return self._values[tob.ticker]

    def value(self, ticker: str) -> float | None:
        return self._values.get(ticker)

    def reset(self, ticker: str | None = None) -> None:
        """Reseta o estado. Útil no EOD em day-trade."""
        if ticker is None:
            self._values.clear()
        else:
            self._values.pop(ticker, None)
