"""BollingerRSIStrategy — mean reversion clássica em ticker individual.

Combina dois indicadores complementares:
- **Bollinger Bands** (preço relativo a média móvel ± k·σ): identifica
  desvios estatísticos do preço em relação à sua média recente.
- **RSI** (Relative Strength Index): mede momentum/exaustão. Acima de 70
  indica overbought; abaixo de 30, oversold.

A confluência dos dois reduz falsos positivos: bandas estatísticas podem
gerar sinal em movimento direcional forte (não-mean-reverting), mas RSI
overbought/oversold filtra esses casos. Resulta em sinais de mean
reversion mais limpos para day trade intraday.

Lógica:
- Janela mínima: `max(ma_period, rsi_period) + 1` bars antes de emitir.
- LONG quando `close <= lower_band` AND `rsi <= rsi_oversold`.
- SHORT quando `close >= upper_band` AND `rsi >= rsi_overbought`.
- FLAT quando RSI cruza `rsi_exit_mid` (default 50) — alvo é a média.
- Reset por sessão: buffers limpos no `on_session_end` (day trade).
"""
from __future__ import annotations

from collections import deque
from datetime import datetime
from statistics import mean, pstdev

from data.ingestion.types import Bar
from features.regime.filter import RegimeFilter
from strategies.base import Signal, SignalType, Strategy


def _rsi(closes: deque[float], period: int) -> float | None:
    """RSI clássico de Wilder (smoothed). Devolve None se janela insuf."""
    if len(closes) <= period:
        return None
    gains = 0.0
    losses = 0.0
    arr = list(closes)
    for i in range(-period, 0):
        diff = arr[i] - arr[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses -= diff
    avg_gain = gains / period
    avg_loss = losses / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


class BollingerRSIStrategy(Strategy):
    def __init__(
        self,
        *,
        ticker: str,
        strategy_id: str = "bollinger_rsi_v1",
        ma_period: int = 50,
        bb_std: float = 2.0,
        rsi_period: int = 14,
        rsi_overbought: float = 70.0,
        rsi_oversold: float = 30.0,
        rsi_exit_mid: float = 50.0,
        regime_filter: RegimeFilter | None = None,
    ) -> None:
        if ma_period < 5 or rsi_period < 2:
            raise ValueError("ma_period >= 5 e rsi_period >= 2 são exigidos")
        if not 0 < rsi_oversold < rsi_overbought < 100:
            raise ValueError("rsi thresholds inválidos")
        self._ticker = ticker
        self._id = f"{strategy_id}__{ticker.split()[0]}"
        self._ma_period = int(ma_period)
        self._bb_std = float(bb_std)
        self._rsi_period = int(rsi_period)
        self._rsi_ob = float(rsi_overbought)
        self._rsi_os = float(rsi_oversold)
        self._rsi_mid = float(rsi_exit_mid)
        self._regime = regime_filter
        self._closes: deque[float] = deque(maxlen=max(ma_period, rsi_period) + 50)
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
        self._closes.append(float(bar.close))
        if len(self._closes) < self._ma_period + 1:
            return None

        # Bollinger
        window = list(self._closes)[-self._ma_period:]
        ma = mean(window)
        sd = pstdev(window) or 0.0
        upper = ma + self._bb_std * sd
        lower = ma - self._bb_std * sd

        # RSI
        rsi = _rsi(self._closes, self._rsi_period)
        if rsi is None:
            return None

        close = float(bar.close)
        new_sig: SignalType | None = None

        # Decisão: confluência Bollinger + RSI nos extremos; saída pelo
        # cruzamento do RSI com a midline (50).
        if close <= lower and rsi <= self._rsi_os:
            new_sig = SignalType.LONG
        elif close >= upper and rsi >= self._rsi_ob:
            new_sig = SignalType.SHORT
        elif (
            self._last_signal is SignalType.LONG and rsi >= self._rsi_mid
        ) or (
            self._last_signal is SignalType.SHORT and rsi <= self._rsi_mid
        ):
            new_sig = SignalType.FLAT

        if new_sig is None or new_sig == self._last_signal:
            return None

        # Filtro de regime (opcional): bloqueia entrada em regime ruim.
        if (new_sig is not SignalType.FLAT
                and self._regime is not None
                and not self._regime.can_trade(self._ticker)):
            return None

        self._last_signal = new_sig
        confidence = self._confidence(close, ma, sd, rsi, new_sig)
        return Signal(
            strategy_id=self._id,
            timestamp=bar.ts_open,
            target_ticker=self._ticker,
            signal=new_sig,
            confidence=confidence,
            features_triggered={
                "close": close,
                "ma": ma,
                "std": sd,
                "upper": upper,
                "lower": lower,
                "rsi": rsi,
                "z": (close - ma) / sd if sd > 0 else 0.0,
                "hour_utc": float(bar.ts_open.hour),
                "minute_utc": float(bar.ts_open.minute),
                "dow": float(bar.ts_open.weekday()),
            },
        )

    def on_session_end(self, session_date) -> None:
        self._closes.clear()
        self._last_signal = None

    def _confidence(
        self,
        close: float,
        ma: float,
        sd: float,
        rsi: float,
        sig: SignalType,
    ) -> float:
        if sig is SignalType.FLAT:
            return 1.0
        # Confiança proporcional à distância normalizada da banda + extremidade
        # do RSI; satura em 1.0 quando ambos no máximo.
        z = abs(close - ma) / sd if sd > 0 else 0.0
        z_score = min(z / 4.0, 1.0)              # z=4 → 1.0
        if sig is SignalType.LONG:
            rsi_score = max(0.0, (self._rsi_os - rsi) / self._rsi_os)
        else:
            rsi_score = max(0.0, (rsi - self._rsi_ob) / (100.0 - self._rsi_ob))
        return min(1.0, 0.5 * z_score + 0.5 * min(rsi_score, 1.0))
