"""FibonacciRetracementStrategy — opera reversões em níveis de Fibonacci.

Identifica swing high e swing low na janela recente, calcula níveis de
retracement (23.6%, 38.2%, 50%, 61.8%, 78.6%) e trata os níveis
intermediários (61.8%, 78.6%) como áreas de suporte/resistência onde
reversões intraday tendem a ocorrer.

Detecção de tendência (lookback N bars):
- Se o swing HIGH é mais recente que o swing LOW → uptrend (cai-rali).
  Níveis são SUPORTES; entradas LONG quando preço retrai a um deles.
- Se o swing LOW é mais recente que o swing HIGH → downtrend.
  Níveis são RESISTÊNCIAS; entradas SHORT quando preço sobe a um deles.

Sinal de entrada: cruzamento (close cruza o nível na direção esperada
de reversão) — i.e., preço estava do lado da tendência principal e
acabou de tocar o nível de retracement.

Saída: cruzamento do nível 38.2% (rali de retorno confirmado) ou flat
forçado pelo overlay/flatten EOD.

Limitações conhecidas:
- Janela retangular (max/min puros) é simples; não detecta swing points
  pivot-based. Em mercados muito ruidosos, pode pegar extremos espúrios.
- Sem stop loss explícito: usa overlay do sistema (max DD, max position)
  e flatten EOD. Para day-trade isso costuma ser suficiente.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime

from data.ingestion.types import Bar
from features.regime.filter import RegimeFilter
from strategies.base import Signal, SignalType, Strategy


class FibonacciRetracementStrategy(Strategy):
    def __init__(
        self,
        *,
        ticker: str,
        strategy_id: str = "fibonacci_v1",
        swing_window: int = 60,
        entry_levels: tuple[float, ...] = (0.618, 0.786),
        exit_level: float = 0.382,
        regime_filter: RegimeFilter | None = None,
    ) -> None:
        if swing_window < 10:
            raise ValueError("swing_window >= 10 é exigido")
        if not entry_levels or any(not 0 < e < 1 for e in entry_levels):
            raise ValueError("entry_levels devem estar em (0, 1)")
        if not 0 < exit_level < min(entry_levels):
            raise ValueError("exit_level deve ser < menor entry_level")
        self._ticker = ticker
        self._id = f"{strategy_id}__{ticker.split()[0]}"
        self._window = int(swing_window)
        self._entry_levels = tuple(sorted(entry_levels))
        self._exit_level = float(exit_level)
        self._regime = regime_filter
        # Buffers rolling — guardamos +5 bars de folga para inspecionar
        # cruzamentos sem precisar de estado adicional.
        self._highs: deque[float] = deque(maxlen=swing_window + 5)
        self._lows: deque[float] = deque(maxlen=swing_window + 5)
        self._closes: deque[float] = deque(maxlen=swing_window + 5)
        self._last_signal: SignalType | None = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def target_ticker(self) -> str:
        return self._ticker

    def on_bar(self, bar: Bar) -> Signal | None:
        if bar.ticker != self._ticker:
            return None
        self._highs.append(float(bar.high))
        self._lows.append(float(bar.low))
        self._closes.append(float(bar.close))
        if len(self._closes) < self._window + 1:
            return None

        # Janela observada (descarta o último, que é o bar corrente — usamos
        # o close prévio pra detectar cruzamento).
        highs = list(self._highs)[-(self._window + 1):-1]
        lows = list(self._lows)[-(self._window + 1):-1]
        i_high = max(range(len(highs)), key=lambda i: highs[i])
        i_low = min(range(len(lows)), key=lambda i: lows[i])
        swing_high = highs[i_high]
        swing_low = lows[i_low]
        rng = swing_high - swing_low
        if rng <= 0:
            return None

        close = float(bar.close)
        prev_close = list(self._closes)[-2]
        new_sig: SignalType | None = None
        triggered_level: float | None = None

        if i_high > i_low:
            # Uptrend: low → high. Suportes em high - range × level.
            for level in self._entry_levels:
                support = swing_high - rng * level
                if prev_close > support and close <= support:
                    new_sig = SignalType.LONG
                    triggered_level = level
                    break
            if new_sig is None and self._last_signal is SignalType.LONG:
                exit_target = swing_high - rng * self._exit_level
                if prev_close < exit_target and close >= exit_target:
                    new_sig = SignalType.FLAT
                    triggered_level = self._exit_level
        else:
            # Downtrend: high → low. Resistências em low + range × level.
            for level in self._entry_levels:
                resistance = swing_low + rng * level
                if prev_close < resistance and close >= resistance:
                    new_sig = SignalType.SHORT
                    triggered_level = level
                    break
            if new_sig is None and self._last_signal is SignalType.SHORT:
                exit_target = swing_low + rng * self._exit_level
                if prev_close > exit_target and close <= exit_target:
                    new_sig = SignalType.FLAT
                    triggered_level = self._exit_level

        if new_sig is None or new_sig == self._last_signal:
            return None

        # Filtro de regime (opcional) — bloqueia só entradas, FLAT passa.
        if (new_sig is not SignalType.FLAT
                and self._regime is not None
                and not self._regime.can_trade(self._ticker)):
            return None

        self._last_signal = new_sig
        # Confiança proporcional à profundidade do retracement (níveis mais
        # profundos = reversões mais "esperadas").
        if new_sig is SignalType.FLAT:
            confidence = 1.0
        else:
            confidence = float(triggered_level or 0.0)

        return Signal(
            strategy_id=self._id,
            timestamp=bar.ts_open,
            target_ticker=self._ticker,
            signal=new_sig,
            confidence=confidence,
            features_triggered={
                "level": triggered_level,
                "swing_high": swing_high,
                "swing_low": swing_low,
                "range": rng,
                "trend": "up" if i_high > i_low else "down",
                "close": close,
                "hour_utc": float(bar.ts_open.hour),
                "minute_utc": float(bar.ts_open.minute),
                "dow": float(bar.ts_open.weekday()),
            },
        )

    def on_session_end(self, session_date) -> None:
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._last_signal = None
