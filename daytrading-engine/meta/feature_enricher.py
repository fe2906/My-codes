"""SignalEnricher — adiciona features de contexto ao Signal antes do meta.

Atualmente, `signal.features_triggered` só contém o que a estratégia
escolhe expor (z, half_life, beta, obi, vpin, …). Para o meta-modelo
usar features temporais e de mercado, enriquecemos o dict ANTES de
passar para o `MetaFeatureExtractor` ou `MetaPipeline`.

Features adicionadas (todas opcionais; chave ausente vira 0 no extractor):
- `hour_utc`         — hora do dia em UTC, [0, 23].
- `minute_utc`       — minuto, [0, 59].
- `dow`              — dia da semana, 0=seg .. 6=dom.
- `bar_realized_vol` — std de log-returns das últimas N bars do ticker do
                       signal, lida do bus.
- `bar_volume_z`     — z-score do volume da última bar vs janela rolling.

`enrich(signal, bus, vol_window=20)` retorna **um novo Signal** com o
dict expandido (não mexe no original).
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import replace
from typing import Iterable

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar
from strategies.base import Signal


class SignalEnricher:
    """Mantém histórico rolling por ticker para computar vol e volume z."""

    def __init__(self, *, vol_window: int = 20, vol_window_volume: int = 50) -> None:
        self._vol_window = int(vol_window)
        self._volume_window = int(vol_window_volume)
        self._closes: dict[str, deque[float]] = {}
        self._volumes: dict[str, deque[float]] = {}

    def update_bar(self, bar: Bar) -> None:
        c = self._closes.setdefault(bar.ticker, deque(maxlen=self._vol_window + 1))
        c.append(float(bar.close))
        v = self._volumes.setdefault(bar.ticker, deque(maxlen=self._volume_window))
        v.append(float(bar.volume))

    def update_bars(self, bars: Iterable[Bar]) -> None:
        for b in bars:
            self.update_bar(b)

    def enrich(self, signal: Signal) -> Signal:
        feats = dict(signal.features_triggered)
        ts = signal.timestamp
        feats["hour_utc"] = float(ts.hour)
        feats["minute_utc"] = float(ts.minute)
        feats["dow"] = float(ts.weekday())
        rv = self._realized_vol(signal.target_ticker)
        if rv is not None:
            feats["bar_realized_vol"] = rv
        vz = self._volume_z(signal.target_ticker)
        if vz is not None:
            feats["bar_volume_z"] = vz
        return replace(signal, features_triggered=feats)

    def _realized_vol(self, ticker: str) -> float | None:
        c = self._closes.get(ticker)
        if c is None or len(c) < 3:
            return None
        rets = []
        prev = None
        for px in c:
            if prev is not None and prev > 0:
                rets.append(math.log(px / prev))
            prev = px
        if len(rets) < 2:
            return None
        m = sum(rets) / len(rets)
        var = sum((r - m) ** 2 for r in rets) / len(rets)
        return math.sqrt(var) if var > 0 else 0.0

    def _volume_z(self, ticker: str) -> float | None:
        v = self._volumes.get(ticker)
        if v is None or len(v) < 5:
            return None
        m = sum(v) / len(v)
        var = sum((x - m) ** 2 for x in v) / len(v)
        std = math.sqrt(var) if var > 0 else 0.0
        if std == 0:
            return None
        return (v[-1] - m) / std
