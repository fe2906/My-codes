"""BarAggregator — agrega `Tick` em `Bar` sintéticos por intervalo de tempo.

Em paper-trading live, o BLPAPI envia ticks contínuos (não bars). O motor
de estratégias usa `Bar` como trigger. Este agregador faz a ponte:
inscreve-se em `bus.on_tick`, agrupa por bucket de tempo (ex.: 60s alinhado
ao minuto UTC), e ao virar de bucket emite `Bar` via `bus.publish_bar`.

Alinhamento por bucket UTC garante que dois processos rodando ao mesmo
tempo geram bars com os mesmos timestamps (não dependem de quando ligaram).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, Tick


@dataclass
class _BarBuilder:
    ticker: str
    bucket_start: datetime
    interval_seconds: int
    open: float
    high: float
    low: float
    close: float
    volume: int
    num_events: int

    def update(self, price: float, size: int) -> None:
        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price
        self.volume += int(size)
        self.num_events += 1

    def to_bar(self) -> Bar:
        return Bar(
            ticker=self.ticker,
            ts_open=self.bucket_start,
            ts_close=self.bucket_start + timedelta(seconds=self.interval_seconds),
            open=self.open, high=self.high, low=self.low, close=self.close,
            volume=self.volume, num_events=self.num_events,
        )


class BarAggregator:
    def __init__(
        self,
        bus: MarketDataBus,
        *,
        interval_seconds: int = 60,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds deve ser positivo")
        self._bus = bus
        self._interval = int(interval_seconds)
        self._state: dict[str, _BarBuilder] = {}
        bus.on_tick(self._on_tick)

    def _bucket_start(self, ts: datetime) -> datetime:
        epoch = int(ts.timestamp())
        bucket = (epoch // self._interval) * self._interval
        return datetime.fromtimestamp(bucket, tz=timezone.utc)

    def _on_tick(self, tick: Tick) -> None:
        # Tick sem preço (raro mas possível em quote-only feeds) é ignorado.
        if tick.price is None:
            return
        bucket_start = self._bucket_start(tick.ts)
        builder = self._state.get(tick.ticker)
        if builder is None:
            self._state[tick.ticker] = _BarBuilder(
                ticker=tick.ticker, bucket_start=bucket_start,
                interval_seconds=self._interval,
                open=tick.price, high=tick.price, low=tick.price, close=tick.price,
                volume=int(max(tick.size, 0)), num_events=1,
            )
            return
        if builder.bucket_start != bucket_start:
            # Fecha o bucket anterior antes de abrir o novo.
            self._bus.publish_bar(builder.to_bar())
            self._state[tick.ticker] = _BarBuilder(
                ticker=tick.ticker, bucket_start=bucket_start,
                interval_seconds=self._interval,
                open=tick.price, high=tick.price, low=tick.price, close=tick.price,
                volume=int(max(tick.size, 0)), num_events=1,
            )
            return
        builder.update(tick.price, max(tick.size, 0))

    def flush(self) -> None:
        """Emite os bars em construção e limpa estado. Chamar no shutdown."""
        for builder in list(self._state.values()):
            self._bus.publish_bar(builder.to_bar())
        self._state.clear()
