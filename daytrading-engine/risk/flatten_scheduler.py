"""Flatten-at-EOD por timer wall-clock — Camada 5 (risk overlay).

Para cada mercado, calcula `flatten_time_utc(market, today, minutes_before_close)`,
spawna uma thread daemon que dorme até esse instante e dispara ordens de
fechamento no `OrderRouter`. Após disparar, o mercado fica "blocked" até o
fim do dia — o dispatcher do runner consulta `is_blocked(ticker)` para
ignorar novos signals de entrada (mantém-se a invariante day-trade).

Idempotente: chamar `start()` mais de uma vez não duplica threads.

Cancelamento: `stop()` sinaliza um Event que interrompe o `wait` das
threads. Útil quando o runner sai antes do flatten (Ctrl+C cedo).

Multi-dia: programa SÓ para hoje. Restart diário é o uso esperado para
paper-trading. Re-arm para dia seguinte fica para uma versão futura se
precisar de runs contínuos.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Callable

from config.instruments import InstrumentSpec
from config.markets import MarketSpec, flatten_time_utc
from data.ingestion.bus import MarketDataBus
from execution.base import Fill, Order, OrderSide, OrderType
from execution.router import OrderRouter

FLATTEN_STRATEGY_ID = "__flatten_eod__"

# Cap do delay programado: 24h. Acima disso, multi-dia exigiria thread
# dormindo dias, o que é frágil (timer drift, rebooting, processo morre).
# O uso esperado é restart diário do runner.
_MAX_DELAY_SECONDS = 24 * 60 * 60

FillObserver = Callable[[Fill], None]


class FlattenScheduler:
    def __init__(
        self,
        *,
        router: OrderRouter,
        instruments: dict[str, InstrumentSpec],
        markets: dict[str, MarketSpec],
        bus: MarketDataBus,
        minutes_before_close: int = 10,
        today_provider: Callable[[], date] = lambda: date.today(),
        on_fill: FillObserver | None = None,
    ) -> None:
        self._router = router
        self._instruments = dict(instruments)
        self._markets = dict(markets)
        self._bus = bus
        self._minutes_before = int(minutes_before_close)
        self._today = today_provider
        self._on_fill = on_fill
        self._stop_evt = threading.Event()
        self._threads: list[threading.Thread] = []
        self._blocked_markets: set[str] = set()
        self._lock = threading.RLock()

    def start(self) -> None:
        """Programa o flatten de cada mercado com pregão hoje. Idempotente."""
        with self._lock:
            if self._threads:
                return
            today = self._today()
            now = datetime.now(timezone.utc)
            for code, market in self._markets.items():
                ft = flatten_time_utc(market, today, self._minutes_before)
                if ft is None:
                    continue   # mercado sem pregão hoje
                delay = (ft - now).total_seconds()
                if delay <= 0 or delay > _MAX_DELAY_SECONDS:
                    continue   # já passou ou multi-dia — não armar
                t = threading.Thread(
                    target=self._wait_then_flatten,
                    args=(code, ft, delay),
                    daemon=True,
                    name=f"flatten-{code}-{today.isoformat()}",
                )
                t.start()
                self._threads.append(t)

    def stop(self) -> None:
        self._stop_evt.set()
        with self._lock:
            threads = list(self._threads)
        for t in threads:
            t.join(timeout=2)

    def is_blocked(self, ticker: str) -> bool:
        spec = self._instruments.get(ticker)
        if spec is None:
            return False
        return spec.market in self._blocked_markets

    def is_market_blocked(self, market_code: str) -> bool:
        return market_code in self._blocked_markets

    def flatten_market(self, market_code: str, ts: datetime) -> list[Fill]:
        """Zera todas as posições não-zero do mercado. Retorna fills.

        Bloqueia o mercado para o resto do dia (estratégia não pode reabrir).
        Idempotente para mercado já bloqueado: nenhuma ordem nova.
        """
        with self._lock:
            if market_code in self._blocked_markets:
                return []
            self._blocked_markets.add(market_code)

        fills: list[Fill] = []
        positions = self._router.executor.current_positions()
        for ticker, qty in list(positions.items()):
            spec = self._instruments.get(ticker)
            if spec is None or spec.market != market_code:
                continue
            price = self._reference_price(ticker)
            if price is None:
                # Sem preço observado para o ticker — não tem como flatten.
                # Cenário improvável: estratégia abriu posição sem nenhum
                # bar/book/tick passar pelo bus. Logar implicitamente via
                # ausência do fill no resultado.
                continue
            side = OrderSide.SELL if qty > 0 else OrderSide.BUY
            order = Order(
                ticker=ticker, side=side, quantity=abs(qty),
                order_type=OrderType.MARKET, reference_price=price,
                strategy_id=FLATTEN_STRATEGY_ID,
            )
            fill = self._router.submit(order)
            fill = replace(fill, timestamp=ts, strategy_id=FLATTEN_STRATEGY_ID)
            fills.append(fill)
            if self._on_fill is not None:
                self._on_fill(fill)
        return fills

    # ---------- internals ----------
    def _wait_then_flatten(self, market_code: str, ts: datetime, delay: float) -> None:
        # Event.wait retorna True se sinalizado antes do timeout.
        if self._stop_evt.wait(timeout=delay):
            return
        self.flatten_market(market_code, ts)

    def _reference_price(self, ticker: str) -> float | None:
        # Preferência: bar (close) → top of book mid → último tick.
        bar = self._bus.latest_bar(ticker)
        if bar is not None:
            return float(bar.close)
        tob = self._bus.top_of_book(ticker)
        if tob is not None and tob.mid is not None:
            return float(tob.mid)
        tick = self._bus.latest_tick(ticker)
        if tick is not None:
            return float(tick.price)
        return None
