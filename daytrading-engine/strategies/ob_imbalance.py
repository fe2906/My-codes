"""Estratégia 1 do briefing — Order Book Imbalance + VPIN.

Lógica:
- LONG quando OBI ≥ obi_long_threshold E VPIN não está em regime tóxico.
- SHORT quando OBI ≤ -obi_short_threshold E VPIN não está em regime tóxico.
- FLAT quando |OBI| ≤ flat_band OU VPIN > vpin_max_threshold (toxicidade
  alta → sair de qualquer exposição).

Importante: esta estratégia consome `TopOfBook` e `Tick` em tempo real do
`MarketDataBus`. NÃO funciona em backtest com bars-only — `OrderBookImbalance`
não tem dado pra computar e a estratégia retorna None em todo bar. Para
backtest histórico de microestrutura precisaríamos de tick data
(`IntradayTickRequest`), que é uma sub-fase futura.

`on_bar` é o "trigger" do motor — usamos a chegada da barra apenas para
eventualmente emitir um signal; a decisão usa o estado mais recente das
features alimentadas pelos callbacks de book/tick no bus.
"""
from __future__ import annotations

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, Tick, TopOfBook
from features.microstructure import VPIN, OrderBookImbalance
from features.regime.filter import RegimeFilter
from strategies.base import Signal, SignalType, Strategy


class OrderBookImbalanceStrategy(Strategy):
    def __init__(
        self,
        *,
        ticker: str,
        strategy_id: str = "ob_imbalance_v1",
        obi_long_threshold: float = 0.20,
        obi_short_threshold: float = 0.20,
        flat_band: float = 0.05,
        vpin_max_threshold: float = 0.30,
        vpin_bucket_volume: int = 1000,
        vpin_window_buckets: int = 50,
        vpin_sigma_window: int = 50,
        obi_ema_alpha: float | None = 0.30,
        min_holding_bars: int = 0,
        regime_filter: RegimeFilter | None = None,
    ) -> None:
        if not 0.0 < flat_band < min(obi_long_threshold, obi_short_threshold):
            raise ValueError(
                "flat_band deve ser positivo e menor que os thresholds de entrada"
            )
        if min_holding_bars < 0:
            raise ValueError("min_holding_bars deve ser >= 0")
        self._strategy_id = strategy_id
        self._ticker = ticker
        self._obi_long = float(obi_long_threshold)
        self._obi_short = float(obi_short_threshold)
        self._flat_band = float(flat_band)
        self._vpin_max = float(vpin_max_threshold)
        self._obi_alpha = obi_ema_alpha
        self._min_holding = int(min_holding_bars)
        self._obi = OrderBookImbalance(ema_alpha=obi_ema_alpha)
        self._vpin = VPIN(
            bucket_volume=vpin_bucket_volume,
            window_buckets=vpin_window_buckets,
            sigma_window=vpin_sigma_window,
        )
        self._regime_filter = regime_filter
        self._last_signal: SignalType = SignalType.FLAT
        # Bars desde a última transição LONG/SHORT — usado pra impor
        # min_holding_bars (evita scalp instantâneo em ruído de OBI).
        self._bars_since_entry: int = 0

    @property
    def id(self) -> str:
        return self._strategy_id

    @property
    def target_ticker(self) -> str:
        return self._ticker

    def bind(self, bus: MarketDataBus) -> None:
        super().bind(bus)
        bus.on_top_of_book(self._on_book, ticker=self._ticker)
        bus.on_tick(self._on_tick, ticker=self._ticker)

    def _on_book(self, tob: TopOfBook) -> None:
        self._obi.update(tob)

    def _on_tick(self, tick: Tick) -> None:
        self._vpin.update_tick(tick)

    def on_bar(self, bar: Bar) -> Signal | None:
        if bar.ticker != self._ticker:
            return None

        # Avança contador de holding (somente se há posição direcional aberta).
        if self._last_signal in (SignalType.LONG, SignalType.SHORT):
            self._bars_since_entry += 1

        obi = self._obi.value(self._ticker)
        if obi is None:
            return None  # sem book ainda — nada a decidir
        vpin = self._vpin.value(self._ticker)

        # Filtro de regime tóxico: VPIN alto força saída de qualquer exposição.
        if vpin is not None and vpin > self._vpin_max:
            return self._maybe_emit(bar, SignalType.FLAT, obi, vpin,
                                    reason="vpin_toxicity")

        # Decisão por OBI.
        if obi >= self._obi_long:
            new_sig = SignalType.LONG
        elif obi <= -self._obi_short:
            new_sig = SignalType.SHORT
        elif abs(obi) <= self._flat_band:
            new_sig = SignalType.FLAT
        else:
            # Zona intermediária: mantém posição atual, sem novo signal.
            return None

        # Min holding: bloqueia mudanças (incluindo FLAT por flat_band)
        # antes de N bars de holding. VPIN toxicity acima é caminho separado.
        if (self._last_signal in (SignalType.LONG, SignalType.SHORT)
                and self._bars_since_entry < self._min_holding):
            return None

        # Filtro de regime: bloqueia ENTRADA (LONG/SHORT) se filter ativo
        # e regime não é favorável. FLAT continua passando — fechar é
        # sempre seguro.
        if (new_sig is not SignalType.FLAT
                and self._regime_filter is not None
                and not self._regime_filter.can_trade(self._ticker)):
            return None

        return self._maybe_emit(bar, new_sig, obi, vpin)

    def _maybe_emit(
        self,
        bar: Bar,
        new_sig: SignalType,
        obi: float,
        vpin: float | None,
        reason: str | None = None,
    ) -> Signal | None:
        if new_sig == self._last_signal:
            return None
        self._last_signal = new_sig
        # Reseta holding counter na transição (próxima entrada começa do zero).
        if new_sig in (SignalType.LONG, SignalType.SHORT):
            self._bars_since_entry = 0
        features: dict = {"obi": obi}
        if vpin is not None:
            features["vpin"] = vpin
        if reason is not None:
            features["reason"] = reason
        confidence = min(abs(obi), 1.0) if new_sig is not SignalType.FLAT else 1.0
        return Signal(
            strategy_id=self.id,
            timestamp=bar.ts_open,
            target_ticker=self._ticker,
            signal=new_sig,
            confidence=confidence,
            features_triggered=features,
        )

    def on_session_end(self, session_date) -> None:
        # Day-trade: cada sessão começa fresh. Reset features e estado interno.
        self._obi = OrderBookImbalance(ema_alpha=self._obi_alpha)
        self._vpin = VPIN(
            bucket_volume=self._vpin._V,                  # noqa: SLF001
            window_buckets=self._vpin._N,                 # noqa: SLF001
            sigma_window=self._vpin._sigma_window,        # noqa: SLF001
        )
        self._last_signal = SignalType.FLAT
