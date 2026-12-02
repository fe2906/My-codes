"""Estratégia 2 do briefing — Mean Reversion em par cointegrado WIN/WDO.

Lógica:
- spread = price_a - β · price_b (β fixo da config).
- z-score = (spread - μ_window) / σ_window.
- Filtro de qualidade: half-life OU > max_half_life_bars → desativa entradas
  (par não está mean-revertendo o suficiente para day-trade).
- Entry:
  - z >= +entry_sigma → SHORT spread = SHORT A, LONG B
  - z <= -entry_sigma → LONG spread  = LONG A, SHORT B
- Exit (FLAT):
  - |z| <= exit_sigma  OU  half-life inválido
- Zona intermediária: mantém posição (sem novo signal).

Emite até DOIS signals por bar (uma perna por ticker), via lista — depende
do refactor de `Strategy.on_bar` aceitar `Signal | list[Signal] | None`.
"""
from __future__ import annotations

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar
from features.cointegration import PairsSpreadEstimator
from features.regime.filter import RegimeFilter
from strategies.base import Signal, SignalType, Strategy


class MeanReversionPairsStrategy(Strategy):
    def __init__(
        self,
        *,
        ticker_a: str,
        ticker_b: str,
        strategy_id: str = "mean_reversion_pairs_v1",
        beta: float = 1.0,
        lookback_bars: int = 60,
        min_samples: int = 20,
        entry_sigma: float = 2.0,
        exit_sigma: float = 0.5,
        max_half_life_bars: float = 20.0,
        beta_window: int | None = None,
        beta_min_samples: int = 20,
        regime_filter: RegimeFilter | None = None,
    ) -> None:
        if not (0.0 < exit_sigma < entry_sigma):
            raise ValueError("exit_sigma deve ser positivo e < entry_sigma")
        self._sid = strategy_id
        self._a = ticker_a
        self._b = ticker_b
        self._beta = float(beta)
        self._lookback = int(lookback_bars)
        self._min_samples = int(min_samples)
        self._entry = float(entry_sigma)
        self._exit = float(exit_sigma)
        self._max_hl = float(max_half_life_bars)
        self._beta_window = beta_window
        self._beta_min_samples = int(beta_min_samples)
        self._regime_filter = regime_filter
        self._estimator = self._build_estimator()
        self._last_a: SignalType = SignalType.FLAT
        self._last_b: SignalType = SignalType.FLAT

    def _build_estimator(self) -> PairsSpreadEstimator:
        return PairsSpreadEstimator(
            self._a, self._b,
            beta=self._beta,
            window=self._lookback,
            min_samples=self._min_samples,
            beta_window=self._beta_window,
            beta_min_samples=self._beta_min_samples,
        )

    @property
    def id(self) -> str:
        return self._sid

    @property
    def target_tickers(self) -> tuple[str, str]:
        return (self._a, self._b)

    def bind(self, bus: MarketDataBus) -> None:
        super().bind(bus)
        # Esta estratégia decide em on_bar (close-to-close), sem precisar de
        # callbacks de tick/book. Se quiser mais granularidade, basta
        # subscribe-se a tick e atualizar o spread mais frequentemente.

    def on_bar(self, bar: Bar) -> list[Signal]:
        if bar.ticker not in (self._a, self._b):
            return []
        self._estimator.update_price(bar.ticker, bar.close)
        stats = self._estimator.stats()
        if stats is None:
            return []

        hl = self._estimator.half_life()
        # Filtro de qualidade: par não mean-revertendo no horizonte do day-trade.
        if hl is None or hl > self._max_hl:
            return self._maybe_force_flat(bar, stats, hl)

        z = stats.z
        if z >= self._entry:
            new_a, new_b = SignalType.SHORT, SignalType.LONG
        elif z <= -self._entry:
            new_a, new_b = SignalType.LONG, SignalType.SHORT
        elif abs(z) <= self._exit:
            new_a, new_b = SignalType.FLAT, SignalType.FLAT
        else:
            return []   # zona intermediária — mantém posição

        # Filtro de regime: bloqueia novas ENTRADAS se filter ativo e
        # regime não favorável. Saídas (FLAT) continuam passando.
        is_entry = SignalType.LONG in (new_a, new_b) or SignalType.SHORT in (new_a, new_b)
        if (is_entry and self._regime_filter is not None
                and not self._regime_filter.can_trade(self._a)
                and not self._regime_filter.can_trade(self._b)):
            return []

        return self._emit_pair(bar, new_a, new_b, stats, hl)

    def _emit_pair(
        self, bar: Bar, new_a: SignalType, new_b: SignalType,
        stats, hl,
    ) -> list[Signal]:
        out: list[Signal] = []
        feat = {
            "z": stats.z, "spread": stats.spread,
            "mean": stats.mean, "std": stats.std,
            "half_life": hl, "n": stats.n,
            "beta": self._estimator.beta,
            # Features temporais para o meta-modelo.
            "hour_utc": float(bar.ts_open.hour),
            "minute_utc": float(bar.ts_open.minute),
            "dow": float(bar.ts_open.weekday()),
        }
        if new_a != self._last_a:
            out.append(self._make(bar, self._a, new_a, feat))
            self._last_a = new_a
        if new_b != self._last_b:
            out.append(self._make(bar, self._b, new_b, feat))
            self._last_b = new_b
        return out

    def _maybe_force_flat(self, bar, stats, hl) -> list[Signal]:
        feat = {"z": stats.z, "half_life": hl,
                "beta": self._estimator.beta, "reason": "no_mean_reversion",
                "hour_utc": float(bar.ts_open.hour),
                "minute_utc": float(bar.ts_open.minute),
                "dow": float(bar.ts_open.weekday())}
        out: list[Signal] = []
        if self._last_a != SignalType.FLAT:
            out.append(self._make(bar, self._a, SignalType.FLAT, feat))
            self._last_a = SignalType.FLAT
        if self._last_b != SignalType.FLAT:
            out.append(self._make(bar, self._b, SignalType.FLAT, feat))
            self._last_b = SignalType.FLAT
        return out

    def _make(self, bar: Bar, ticker: str, sig: SignalType, feat: dict) -> Signal:
        # Confidence: |z| / entry_sigma, capado em 1.0.
        confidence = (
            min(abs(feat.get("z", 0.0)) / self._entry, 1.0)
            if sig is not SignalType.FLAT else 1.0
        )
        return Signal(
            strategy_id=self._sid,
            timestamp=bar.ts_open,
            target_ticker=ticker,
            signal=sig,
            confidence=confidence,
            features_triggered=feat,
        )

    def on_session_end(self, session_date) -> None:
        self._estimator.reset()
        self._last_a = SignalType.FLAT
        self._last_b = SignalType.FLAT
