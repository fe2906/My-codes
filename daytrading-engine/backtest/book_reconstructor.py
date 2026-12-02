"""Reconstrução aproximada do top of book a partir de ticks BID/ASK isolados.

`IntradayTickRequest` da Bloomberg retorna ticks como `TRADE`, `BID`, ou
`ASK` com price + size. Este módulo consome esses ticks e produz
`TopOfBook` updates no bus, permitindo que estratégias OBI/VPIN
trabalhem em backtest histórico (sem book-depth real).

Limitação conhecida: book real tem dezenas de níveis e atualiza
síncrono com mudanças de quantidade no book, não só nos preços top.
A reconstrução aqui é apenas top-of-book aproximado a partir do último
BID/ASK observado. Edge da microestrutura é parcial vs. usar o book real
em produção.
"""
from __future__ import annotations

from datetime import datetime

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Tick, TickType, TopOfBook


class TopOfBookReconstructor:
    """Mantém último BID e ASK por ticker; emite TopOfBook quando ambos
    estão definidos e algum deles atualiza."""

    def __init__(self, bus: MarketDataBus) -> None:
        self._bus = bus
        self._bid: dict[str, tuple[float, int]] = {}
        self._ask: dict[str, tuple[float, int]] = {}

    def on_tick(self, tick: Tick) -> None:
        if tick.tick_type is TickType.BID:
            self._bid[tick.ticker] = (float(tick.price), int(tick.size or 0))
            self._maybe_publish(tick.ticker, tick.ts)
        elif tick.tick_type is TickType.ASK:
            self._ask[tick.ticker] = (float(tick.price), int(tick.size or 0))
            self._maybe_publish(tick.ticker, tick.ts)

    def _maybe_publish(self, ticker: str, ts: datetime) -> None:
        bid = self._bid.get(ticker)
        ask = self._ask.get(ticker)
        if bid is None or ask is None:
            return
        self._bus.publish_top_of_book(TopOfBook(
            ticker=ticker, ts=ts,
            bid=bid[0], bid_size=bid[1],
            ask=ask[0], ask_size=ask[1],
        ))
