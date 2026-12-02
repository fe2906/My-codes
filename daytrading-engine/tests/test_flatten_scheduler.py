"""FlattenScheduler: zera posições do mercado, bloqueia reabertura, respeita
fonte de preço de referência. Tests cobrem a lógica de flatten direta
(`flatten_market`) e o agendamento."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from config.environment import ExecutionEnvironment
from config.instruments import InstrumentSpec
from config.markets import MarketSpec
from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, Tick, TickType, TopOfBook
from execution.base import Order, OrderSide, OrderType
from execution.router import OrderRouter
from risk.flatten_scheduler import FLATTEN_STRATEGY_ID, FlattenScheduler


WDO = "WDOA Curncy"
AAPL = "AAPL UW Equity"


B3 = MarketSpec(code="B3", timezone="America/Sao_Paulo",
                calendar="BMF", currency="BRL")
XNAS = MarketSpec(code="XNAS", timezone="America/New_York",
                  calendar="NASDAQ", currency="USD")

WDO_SPEC = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)
AAPL_SPEC = InstrumentSpec(
    bbg_ticker=AAPL, contract_code_prefix="AAPL", market="XNAS",
    point_value=1.0, tick_size_points=0.01,
    margin_pct_daytrade=0.30, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)

INSTRUMENTS = {WDO: WDO_SPEC, AAPL: AAPL_SPEC}
MARKETS = {"B3": B3, "XNAS": XNAS}


def _ts(s: str = "2026-05-04T20:00:00") -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _open_position(router: OrderRouter, ticker: str, qty: int, price: float) -> None:
    """Abre posição direta no executor (atalho de teste)."""
    side = OrderSide.BUY if qty > 0 else OrderSide.SELL
    order = Order(ticker=ticker, side=side, quantity=abs(qty),
                  order_type=OrderType.MARKET, reference_price=price,
                  strategy_id="test")
    router.submit(order)


@pytest.fixture
def setup():
    bus = MarketDataBus()
    router = OrderRouter(ExecutionEnvironment.PAPER)
    sched = FlattenScheduler(
        router=router, instruments=INSTRUMENTS, markets=MARKETS, bus=bus,
        minutes_before_close=10,
        today_provider=lambda: date(2026, 5, 4),
    )
    return router, bus, sched


def test_flatten_market_zeros_positions(setup):
    router, bus, sched = setup
    _open_position(router, WDO, qty=2, price=5_120.0)
    bus.publish_bar(Bar(ticker=WDO, ts_open=_ts(), ts_close=_ts(),
                        open=5_125.0, high=5_125.0, low=5_125.0, close=5_125.0,
                        volume=10, num_events=1))

    fills = sched.flatten_market("B3", _ts())

    assert len(fills) == 1
    assert fills[0].ticker == WDO
    assert fills[0].quantity == 2
    assert fills[0].side is OrderSide.SELL
    assert fills[0].strategy_id == FLATTEN_STRATEGY_ID
    assert router.executor.current_positions() == {}


def test_flatten_market_ignores_other_markets(setup):
    router, bus, sched = setup
    _open_position(router, WDO, qty=1, price=5_120.0)
    _open_position(router, AAPL, qty=10, price=180.0)
    bus.publish_bar(Bar(ticker=WDO, ts_open=_ts(), ts_close=_ts(),
                        open=5_125.0, high=5_125.0, low=5_125.0, close=5_125.0,
                        volume=10, num_events=1))
    bus.publish_bar(Bar(ticker=AAPL, ts_open=_ts(), ts_close=_ts(),
                        open=181.0, high=181.0, low=181.0, close=181.0,
                        volume=100, num_events=10))

    sched.flatten_market("B3", _ts())

    assert router.executor.get_position(WDO) == 0
    assert router.executor.get_position(AAPL) == 10  # XNAS intacto


def test_flatten_uses_last_bar_close_as_reference():
    bus = MarketDataBus()
    router = OrderRouter(ExecutionEnvironment.PAPER)
    sched = FlattenScheduler(router=router, instruments=INSTRUMENTS,
                             markets=MARKETS, bus=bus)
    _open_position(router, WDO, 1, 5_120.0)
    bus.publish_bar(Bar(ticker=WDO, ts_open=_ts(), ts_close=_ts(),
                        open=5_130.0, high=5_130.0, low=5_130.0, close=5_130.0,
                        volume=10, num_events=1))
    fills = sched.flatten_market("B3", _ts())
    assert fills[0].price == 5_130.0


def test_flatten_falls_back_to_top_of_book_mid():
    bus = MarketDataBus()
    router = OrderRouter(ExecutionEnvironment.PAPER)
    sched = FlattenScheduler(router=router, instruments=INSTRUMENTS,
                             markets=MARKETS, bus=bus)
    _open_position(router, WDO, 1, 5_120.0)
    # Sem bar; só book.
    bus.publish_top_of_book(TopOfBook(ticker=WDO, ts=_ts(),
                                      bid=5_125.0, bid_size=10,
                                      ask=5_125.5, ask_size=10))
    fills = sched.flatten_market("B3", _ts())
    assert fills[0].price == 5_125.25  # mid


def test_flatten_falls_back_to_last_tick():
    bus = MarketDataBus()
    router = OrderRouter(ExecutionEnvironment.PAPER)
    sched = FlattenScheduler(router=router, instruments=INSTRUMENTS,
                             markets=MARKETS, bus=bus)
    _open_position(router, WDO, 1, 5_120.0)
    bus.publish_tick(Tick(ticker=WDO, ts=_ts(), tick_type=TickType.TRADE,
                          price=5_127.5, size=1))
    fills = sched.flatten_market("B3", _ts())
    assert fills[0].price == 5_127.5


def test_flatten_skips_when_no_reference_price():
    bus = MarketDataBus()
    router = OrderRouter(ExecutionEnvironment.PAPER)
    sched = FlattenScheduler(router=router, instruments=INSTRUMENTS,
                             markets=MARKETS, bus=bus)
    _open_position(router, WDO, 1, 5_120.0)
    # Bus vazio: nenhum bar/book/tick para WDO.
    fills = sched.flatten_market("B3", _ts())
    assert fills == []
    assert router.executor.get_position(WDO) == 1   # posição não foi tocada


def test_market_blocked_after_flatten(setup):
    router, bus, sched = setup
    bus.publish_bar(Bar(ticker=WDO, ts_open=_ts(), ts_close=_ts(),
                        open=5_125.0, high=5_125.0, low=5_125.0, close=5_125.0,
                        volume=10, num_events=1))
    assert sched.is_blocked(WDO) is False
    sched.flatten_market("B3", _ts())
    assert sched.is_blocked(WDO) is True
    assert sched.is_market_blocked("B3") is True
    assert sched.is_market_blocked("XNAS") is False


def test_flatten_idempotent_for_blocked_market(setup):
    router, bus, sched = setup
    _open_position(router, WDO, 1, 5_120.0)
    bus.publish_bar(Bar(ticker=WDO, ts_open=_ts(), ts_close=_ts(),
                        open=5_125.0, high=5_125.0, low=5_125.0, close=5_125.0,
                        volume=10, num_events=1))
    fills_1 = sched.flatten_market("B3", _ts())
    # 2ª chamada não deve gerar fills (mercado já bloqueado).
    fills_2 = sched.flatten_market("B3", _ts())
    assert len(fills_1) == 1
    assert fills_2 == []


def test_short_position_flattened_with_buy(setup):
    router, bus, sched = setup
    _open_position(router, WDO, qty=-3, price=5_120.0)
    bus.publish_bar(Bar(ticker=WDO, ts_open=_ts(), ts_close=_ts(),
                        open=5_115.0, high=5_115.0, low=5_115.0, close=5_115.0,
                        volume=10, num_events=1))
    fills = sched.flatten_market("B3", _ts())
    assert fills[0].side is OrderSide.BUY
    assert fills[0].quantity == 3


def test_start_skips_holidays(setup):
    """Em feriado B3, scheduler não deve programar thread."""
    router, bus, _ = setup
    sched = FlattenScheduler(
        router=router, instruments=INSTRUMENTS, markets={"B3": B3}, bus=bus,
        today_provider=lambda: date(2026, 5, 1),  # Dia do Trabalho
    )
    sched.start()
    # Sem mercado aberto hoje → nenhuma thread programada.
    assert sched._threads == []  # noqa: SLF001
    sched.stop()


def test_start_ignores_past_flatten_time(setup):
    """Se já passou da hora, não programa thread."""
    router, bus, _ = setup
    # 2026-04-30 é dia de pregão B3, close 20:00 UTC, flatten 19:50 UTC.
    sched = FlattenScheduler(
        router=router, instruments=INSTRUMENTS, markets={"B3": B3}, bus=bus,
        today_provider=lambda: date(2026, 4, 30),
    )
    # Estamos no momento atual (provavelmente >> 2026-04-30 19:50 UTC).
    sched.start()
    # Threads zero porque delay <= 0.
    assert sched._threads == []  # noqa: SLF001
    sched.stop()


def test_start_is_idempotent(setup):
    """Chamar start() duas vezes não deve duplicar threads."""
    router, bus, sched = setup
    # Próximo dia útil B3 → delay positivo, dentro do cap de 24h se rodado
    # no dia anterior; com cap, scheduler ignora se passar de 24h. Para
    # robustez, usamos hoje + 1 dia, e contagem é estável independente do dia.
    sched._today = lambda: date.today() + timedelta(days=1)  # noqa: SLF001
    sched.start()
    n1 = len(sched._threads)
    sched.start()
    n2 = len(sched._threads)
    assert n1 == n2
    sched.stop()


def test_stop_cancels_pending_threads(setup):
    """stop() deve completar rápido mesmo com threads pendentes."""
    import time as _time
    router, bus, sched = setup
    sched._today = lambda: date.today() + timedelta(days=1)  # noqa: SLF001
    sched.start()
    started = _time.time()
    sched.stop()
    elapsed = _time.time() - started
    assert elapsed < 3.0    # join com timeout=2; deve voltar rápido


def test_on_fill_observer_invoked(setup):
    router, bus, _ = setup
    seen = []
    sched = FlattenScheduler(
        router=router, instruments=INSTRUMENTS, markets=MARKETS, bus=bus,
        on_fill=seen.append,
    )
    _open_position(router, WDO, 1, 5_120.0)
    bus.publish_bar(Bar(ticker=WDO, ts_open=_ts(), ts_close=_ts(),
                        open=5_125.0, high=5_125.0, low=5_125.0, close=5_125.0,
                        volume=10, num_events=1))
    sched.flatten_market("B3", _ts())
    assert len(seen) == 1
    assert seen[0].ticker == WDO
