"""Features para pares cointegrados — spread + estatísticas + half-life OU.

Modelo:
- spread_t = price_a_t - β · price_b_t
- β pode ser **fixo** (parametrizado) ou **rolling** estimado via OLS
  `β = cov(a, b) / var(b)` sobre janela rolling.
- Janela de z-score: rolling do spread sobre `window` últimos pares.
- Half-life via OU: regredir Δs = α + β_ar · s_prev,
  half_life = -ln(2) / β_ar (válido apenas se β_ar < 0).

Estado interno mantém os pares (a, b) — não os spreads — para que ao
atualizar β o spread seja recalculado com o β corrente. Sem isso,
spreads acumulados com β antigo causariam z-score inconsistente.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass


@dataclass
class SpreadStats:
    spread: float
    mean: float
    std: float
    z: float
    n: int


class PairsSpreadEstimator:
    """Spread, z-score, half-life, e β (fixo ou rolling).

    Args:
        ticker_a, ticker_b: tickers do par.
        beta: valor inicial de β (também usado se `beta_window` é None).
        window: janela rolling do z-score (em pares).
        min_samples: mínimo de pares antes de emitir stats.
        beta_window: se int, ativa β rolling com essa janela. None = fixo.
        beta_min_samples: mínimo de pares antes de estimar β rolling.
            Antes disso, mantém o β fixo inicial.
    """

    def __init__(
        self,
        ticker_a: str,
        ticker_b: str,
        *,
        beta: float = 1.0,
        window: int = 60,
        min_samples: int = 10,
        beta_window: int | None = None,
        beta_min_samples: int = 20,
    ) -> None:
        if window < 2:
            raise ValueError("window deve ser >= 2")
        if min_samples < 2 or min_samples > window:
            raise ValueError("min_samples deve estar em [2, window]")
        if beta_window is not None:
            if beta_window < 2:
                raise ValueError("beta_window deve ser >= 2")
            if beta_min_samples < 2 or beta_min_samples > beta_window:
                raise ValueError("beta_min_samples deve estar em [2, beta_window]")

        self._a = ticker_a
        self._b = ticker_b
        self._fixed_beta = float(beta)
        self._current_beta = float(beta)
        self._window = int(window)
        self._min = int(min_samples)
        self._beta_window = int(beta_window) if beta_window else None
        self._beta_min = int(beta_min_samples) if beta_window else 0

        # Mantém o suficiente para alimentar tanto o z-score quanto a
        # estimação de β. Quando β muda, todos os spreads são derivados de
        # `_pairs` × β corrente — sem inconsistência.
        max_len = max(self._window, self._beta_window or 0)
        self._pairs: deque[tuple[float, float]] = deque(maxlen=max_len)
        self._last_a: float | None = None
        self._last_b: float | None = None
        # dirty flags: par só é commitado quando AMBOS preços foram
        # atualizados desde o último commit. Sem isso, um update de A
        # registra (a_novo, b_velho) e o subsequente de B registra
        # (a_novo, b_novo) — duplicação que enviesa β.
        self._dirty_a = False
        self._dirty_b = False

    @property
    def beta(self) -> float:
        return self._current_beta

    @property
    def is_rolling_beta(self) -> bool:
        return self._beta_window is not None

    def update_price(self, ticker: str, price: float) -> float | None:
        if ticker == self._a:
            self._last_a = float(price)
            self._dirty_a = True
        elif ticker == self._b:
            self._last_b = float(price)
            self._dirty_b = True
        else:
            return None

        if self._last_a is None or self._last_b is None:
            return None
        # Espera ambos os lados ficarem dirty antes de commitar — evita
        # registrar par com lado defasado.
        if not (self._dirty_a and self._dirty_b):
            return None

        self._pairs.append((self._last_a, self._last_b))
        self._dirty_a = False
        self._dirty_b = False

        if self._beta_window is not None:
            self._maybe_update_beta()
        return self._last_a - self._current_beta * self._last_b

    def stats(self) -> SpreadStats | None:
        spreads = self._spreads_window()
        n = len(spreads)
        if n < self._min:
            return None
        m = sum(spreads) / n
        var = sum((x - m) ** 2 for x in spreads) / n
        std = math.sqrt(var)
        if std == 0.0:
            return None
        last = spreads[-1]
        return SpreadStats(spread=last, mean=m, std=std, z=(last - m) / std, n=n)

    def half_life(self) -> float | None:
        spreads = self._spreads_window()
        n = len(spreads)
        if n < max(self._min, 20):
            return None
        xs_prev = spreads[:-1]
        dxs = [spreads[i + 1] - spreads[i] for i in range(n - 1)]
        m_x = sum(xs_prev) / len(xs_prev)
        m_dx = sum(dxs) / len(dxs)
        cov = sum((p - m_x) * (d - m_dx) for p, d in zip(xs_prev, dxs)) / len(xs_prev)
        var_x = sum((p - m_x) ** 2 for p in xs_prev) / len(xs_prev)
        if var_x == 0.0:
            return None
        beta_ar = cov / var_x
        if beta_ar >= 0.0:
            return None
        return -math.log(2.0) / beta_ar

    def reset(self) -> None:
        self._pairs.clear()
        self._last_a = None
        self._last_b = None
        self._dirty_a = False
        self._dirty_b = False
        self._current_beta = self._fixed_beta

    # ---------- internos ----------
    def _spreads_window(self) -> list[float]:
        # Últimos `window` pares × β corrente.
        recent = list(self._pairs)[-self._window:]
        return [a - self._current_beta * b for a, b in recent]

    def _maybe_update_beta(self) -> None:
        assert self._beta_window is not None
        recent = list(self._pairs)[-self._beta_window:]
        n = len(recent)
        if n < self._beta_min:
            return
        sum_a = sum(p[0] for p in recent)
        sum_b = sum(p[1] for p in recent)
        mean_a = sum_a / n
        mean_b = sum_b / n
        cov = sum((p[0] - mean_a) * (p[1] - mean_b) for p in recent) / n
        var_b = sum((p[1] - mean_b) ** 2 for p in recent) / n
        if var_b <= 0.0:
            return
        self._current_beta = cov / var_b
