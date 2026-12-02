"""HMM Regime Detector — Estratégia 3 do briefing.

Modelo: Gaussian HMM (`hmmlearn`) sobre features [log_return, realized_vol]
de bars 1-min. Não emite signals de trade — é um FILTRO consumido por
outras estratégias para decidir se operam ou ficam flat.

Interface:
- `update(bar)`: alimenta com novo bar, atualiza estado.
- `current_state(ticker)`: int ou None se ainda não treinado.
- `state_probabilities(ticker)`: list[float] (soma 1).
- `state_means(ticker)`: list[(mean_return, mean_vol)] por estado, útil para
  rotular qual estado é "low_vol" vs "high_vol" (estados são índices
  arbitrários até serem ordenados por estatística).

Re-treino: a cada `retrain_every_bars` (default 120 = ~2h em bars de 1min),
o modelo refit com a janela acumulada do dia. Em produção day-trade,
basta retreinar dentro da sessão; warm-start do próximo dia opcional.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Iterable

import numpy as np
from hmmlearn.hmm import GaussianHMM

from data.ingestion.types import Bar


class HMMRegimeDetector:
    def __init__(
        self,
        *,
        n_states: int = 2,
        vol_window: int = 5,
        warmup_bars: int = 100,
        retrain_every_bars: int = 120,
        random_state: int = 42,
        n_iter: int = 50,
    ) -> None:
        if n_states < 2:
            raise ValueError("n_states deve ser >= 2")
        if vol_window < 2:
            raise ValueError("vol_window deve ser >= 2")
        if warmup_bars < n_states * 5:
            raise ValueError("warmup_bars muito baixo para o nº de estados")
        self._n_states = int(n_states)
        self._vol_window = int(vol_window)
        self._warmup = int(warmup_bars)
        self._retrain_every = int(retrain_every_bars)
        self._random_state = int(random_state)
        self._n_iter = int(n_iter)

        self._closes: dict[str, list[float]] = defaultdict(list)
        self._returns: dict[str, list[float]] = defaultdict(list)
        self._models: dict[str, GaussianHMM] = {}
        self._last_state: dict[str, int] = {}
        self._bars_since_retrain: dict[str, int] = defaultdict(int)

    @property
    def n_states(self) -> int:
        return self._n_states

    def update(self, bar: Bar) -> int | None:
        ticker = bar.ticker
        closes = self._closes[ticker]
        closes.append(float(bar.close))
        if len(closes) < 2:
            return None
        if closes[-2] <= 0:
            return None
        ret = math.log(closes[-1] / closes[-2])
        self._returns[ticker].append(ret)

        if len(self._returns[ticker]) < self._warmup:
            return None

        need_fit = (
            ticker not in self._models
            or self._bars_since_retrain[ticker] >= self._retrain_every
        )
        if need_fit:
            self._fit(ticker)
            self._bars_since_retrain[ticker] = 0
        else:
            self._bars_since_retrain[ticker] += 1

        return self._infer(ticker)

    def current_state(self, ticker: str) -> int | None:
        return self._last_state.get(ticker)

    def state_probabilities(self, ticker: str) -> list[float] | None:
        model = self._models.get(ticker)
        if model is None:
            return None
        X = self._features_matrix(ticker)
        if len(X) == 0:
            return None
        return model.predict_proba(X)[-1].tolist()

    def state_means(self, ticker: str) -> list[tuple[float, float]] | None:
        """Retorna (mean_return, mean_vol) por estado. Útil para rotular."""
        model = self._models.get(ticker)
        if model is None:
            return None
        return [(float(m[0]), float(m[1])) for m in model.means_]

    def low_vol_state(self, ticker: str) -> int | None:
        """Índice do estado com menor mean_vol — útil como atalho para
        consumidores que querem 'regime calmo'."""
        means = self.state_means(ticker)
        if means is None:
            return None
        return int(min(range(len(means)), key=lambda i: means[i][1]))

    def reset(self, ticker: str | None = None) -> None:
        if ticker is None:
            self._closes.clear()
            self._returns.clear()
            self._models.clear()
            self._last_state.clear()
            self._bars_since_retrain.clear()
            return
        for d in (self._closes, self._returns, self._models,
                  self._last_state, self._bars_since_retrain):
            d.pop(ticker, None)

    # ---------- internos ----------
    def _features_matrix(self, ticker: str) -> np.ndarray:
        rets = self._returns[ticker]
        n = len(rets)
        if n == 0:
            return np.zeros((0, 2))
        vols = self._rolling_vol(rets, self._vol_window)
        X = np.empty((n, 2), dtype=float)
        X[:, 0] = rets
        X[:, 1] = vols
        return X

    @staticmethod
    def _rolling_vol(values: Iterable[float], window: int) -> list[float]:
        vals = list(values)
        out: list[float] = []
        for i in range(len(vals)):
            w = vals[max(0, i - window + 1):i + 1]
            if len(w) < 2:
                out.append(0.0)
                continue
            m = sum(w) / len(w)
            var = sum((x - m) ** 2 for x in w) / len(w)
            out.append(math.sqrt(var))
        return out

    def _fit(self, ticker: str) -> None:
        X = self._features_matrix(ticker)
        if len(X) < self._n_states * 5:
            return
        model = GaussianHMM(
            n_components=self._n_states,
            covariance_type="full",
            random_state=self._random_state,
            n_iter=self._n_iter,
        )
        try:
            model.fit(X)
            self._models[ticker] = model
        except Exception:
            # Convergência pode falhar com séries muito curtas/degeneradas.
            # Mantém o modelo anterior se houver; senão segue sem modelo.
            pass

    def _infer(self, ticker: str) -> int | None:
        model = self._models.get(ticker)
        if model is None:
            return None
        X = self._features_matrix(ticker)
        states = model.predict(X)
        last = int(states[-1])
        self._last_state[ticker] = last
        return last
