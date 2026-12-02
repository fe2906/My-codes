"""Open Range Breakout (ORB) — nova estratégia day-trade.

Lógica:
1. Nos primeiros `range_minutes` da sessão, acumula high/low do range
   (sem emitir signal).
2. Após o range fechar:
   - close > range_high  → LONG
   - close < range_low   → SHORT
   - dentro do range     → FLAT (zona neutra) ou mantém posição
3. Stop loss opcional: se já entrou LONG e close cruza range_low → FLAT
   (stop). Análogo para SHORT.
4. Target opcional: amplitude × `target_multiple` a favor → FLAT (take).
5. Engine flatten-at-EOD garante que toda posição fecha no virar do dia.

Por design, complementa a `MeanReversionPairsStrategy`: opera em sessões
com trend (gap de abertura + continuação), enquanto mean reversion opera
em ranging.

A "abertura da sessão" usa o `MarketSpec.session_window_utc`. Em B3 isso
é 13:00 UTC; em XNAS é 13:30 UTC. O range fecha em
`session_open + range_minutes`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from config.instruments import InstrumentSpec, default_instruments
from config.markets import MarketSpec, default_markets, session_window_utc
from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar
from features.regime.filter import RegimeFilter
from strategies.base import Signal, SignalType, Strategy


@dataclass
class _SessionState:
    session_date: date
    range_close_utc: datetime
    range_high: float | None = None
    range_low: float | None = None
    in_range_bars: int = 0
    last_signal: SignalType = SignalType.FLAT
    entry_price: float | None = None
    trades_today: int = 0


class OpenRangeBreakoutStrategy(Strategy):
    def __init__(
        self,
        *,
        ticker: str,
        strategy_id: str = "orb_v1",
        range_minutes: int = 30,
        target_multiple: float | None = 1.5,
        stop_at_opposite_range: bool = True,
        max_trades_per_day: int = 1,
        instruments: dict[str, InstrumentSpec] | None = None,
        markets: dict[str, MarketSpec] | None = None,
        regime_filter: RegimeFilter | None = None,
    ) -> None:
        if range_minutes < 1:
            raise ValueError("range_minutes deve ser >= 1")
        if target_multiple is not None and target_multiple <= 0:
            raise ValueError("target_multiple deve ser positivo ou None")
        if max_trades_per_day < 1:
            raise ValueError("max_trades_per_day deve ser >= 1")
        self._sid = strategy_id
        self._ticker = ticker
        self._range_minutes = int(range_minutes)
        self._target_mult = target_multiple
        self._stop_opposite = bool(stop_at_opposite_range)
        self._max_trades = int(max_trades_per_day)
        self._instruments = instruments or default_instruments()
        self._markets = markets or default_markets()
        self._regime_filter = regime_filter
        self._state: _SessionState | None = None

    @property
    def id(self) -> str:
        return self._sid

    @property
    def target_ticker(self) -> str:
        return self._ticker

    def bind(self, bus: MarketDataBus) -> None:
        super().bind(bus)
        # Estratégia decide só com bars.

    def on_bar(self, bar: Bar) -> Signal | None:
        if bar.ticker != self._ticker:
            return None

        # Determina sessão e horários da sessão.
        spec = self._instruments.get(self._ticker)
        if spec is None:
            return None
        market = self._markets.get(spec.market)
        if market is None:
            return None
        from config.markets import session_date as _session_date_fn
        sd = _session_date_fn(market, bar.ts_open)
        win = session_window_utc(market, sd)
        if win is None:
            return None    # mercado fechado nessa data

        open_utc, close_utc = win
        range_close_utc = open_utc + timedelta(minutes=self._range_minutes)

        # Estado novo se sessão mudou.
        st = self._state
        if st is None or st.session_date != sd:
            st = _SessionState(session_date=sd, range_close_utc=range_close_utc)
            self._state = st

        # Acumula range enquanto bar está dentro da janela inicial.
        if bar.ts_open < range_close_utc:
            st.range_high = (bar.high if st.range_high is None
                             else max(st.range_high, bar.high))
            st.range_low = (bar.low if st.range_low is None
                            else min(st.range_low, bar.low))
            st.in_range_bars += 1
            return None

        # Range já está definido; precisamos de high/low válidos.
        if st.range_high is None or st.range_low is None:
            return None

        # Saída por stop ou target já em posição.
        if st.last_signal is SignalType.LONG:
            if self._stop_opposite and bar.low <= st.range_low:
                return self._emit(bar, SignalType.FLAT, st, reason="stop")
            if self._target_mult is not None and st.entry_price is not None:
                amp = st.range_high - st.range_low
                target_price = st.entry_price + self._target_mult * amp
                if bar.high >= target_price:
                    return self._emit(bar, SignalType.FLAT, st, reason="target")
        elif st.last_signal is SignalType.SHORT:
            if self._stop_opposite and bar.high >= st.range_high:
                return self._emit(bar, SignalType.FLAT, st, reason="stop")
            if self._target_mult is not None and st.entry_price is not None:
                amp = st.range_high - st.range_low
                target_price = st.entry_price - self._target_mult * amp
                if bar.low <= target_price:
                    return self._emit(bar, SignalType.FLAT, st, reason="target")

        # Ainda não chegou ao limite de trades.
        if st.trades_today >= self._max_trades:
            return None

        # Sem posição: detecta breakout.
        if st.last_signal is SignalType.FLAT:
            if bar.close > st.range_high:
                return self._maybe_enter(bar, SignalType.LONG, st)
            if bar.close < st.range_low:
                return self._maybe_enter(bar, SignalType.SHORT, st)

        return None

    def _maybe_enter(
        self, bar: Bar, side: SignalType, st: _SessionState,
    ) -> Signal | None:
        if (self._regime_filter is not None
                and not self._regime_filter.can_trade(self._ticker)):
            return None
        return self._emit(bar, side, st, reason="breakout")

    def _emit(
        self, bar: Bar, side: SignalType, st: _SessionState, *,
        reason: str,
    ) -> Signal:
        st.last_signal = side
        if side is SignalType.FLAT:
            st.entry_price = None
        else:
            st.entry_price = bar.close
            st.trades_today += 1
        amp = ((st.range_high - st.range_low)
               if (st.range_high is not None and st.range_low is not None)
               else 0.0)
        return Signal(
            strategy_id=self._sid,
            timestamp=bar.ts_open,
            target_ticker=self._ticker,
            signal=side,
            confidence=1.0,
            features_triggered={
                "reason": reason,
                "range_high": st.range_high,
                "range_low": st.range_low,
                "range_amplitude": amp,
                "in_range_bars": float(st.in_range_bars),
                "hour_utc": float(bar.ts_open.hour),
                "minute_utc": float(bar.ts_open.minute),
                "dow": float(bar.ts_open.weekday()),
            },
        )

    def on_session_end(self, session_date) -> None:
        # Estado é por sessão; será recriado na próxima bar.
        self._state = None
