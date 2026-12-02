"""dispatch_signal: travas (flatten + overlay) + sizing + submit."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backtest.sizer import FixedContractSizer
from config.environment import ExecutionEnvironment
from config.instruments import InstrumentSpec
from config.markets import MarketSpec
from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar
from execution.base import OrderSide
from execution.dispatch import dispatch_signal
from execution.router import OrderRouter
from risk.flatten_scheduler import FlattenScheduler
from risk.overlay import RiskLimits, RiskOverlay
from strategies.base import Signal, SignalType


WDO = "WDOA Curncy"
WDO_SPEC = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)
B3 = MarketSpec(code="B3", timezone="America/Sao_Paulo",
                calendar="BMF", currency="BRL")


def _ts() -> datetime:
    return datetime(2026, 5, 4, 13, 30, tzinfo=timezone.utc)


def _signal(side: SignalType, ticker: str = WDO) -> Signal:
    return Signal(strategy_id="x", timestamp=_ts(),
                  target_ticker=ticker, signal=side)


@pytest.fixture
def setup():
    router = OrderRouter(ExecutionEnvironment.PAPER)
    sizer = FixedContractSizer(contracts=1)
    overlay = RiskOverlay(
        limits=RiskLimits(aum_brl=100_000.0),
        instruments={WDO: WDO_SPEC},
        get_position=lambda t: router.position(t),
    )
    sched = FlattenScheduler(
        router=router, instruments={WDO: WDO_SPEC},
        markets={"B3": B3}, bus=MarketDataBus(),
    )
    return router, sizer, overlay, sched


def test_long_passes_when_no_blocks(setup):
    router, sizer, overlay, sched = setup
    r = dispatch_signal(_signal(SignalType.LONG),
                        bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=overlay)
    assert r.blocked is False
    assert r.fill is not None
    assert r.fill.side is OrderSide.BUY
    assert r.fill.quantity == 1
    assert router.position(WDO) == 1


def test_short_emits_sell(setup):
    router, sizer, overlay, sched = setup
    r = dispatch_signal(_signal(SignalType.SHORT),
                        bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=overlay)
    assert r.fill.side is OrderSide.SELL
    assert router.position(WDO) == -1


def test_flat_zero_position_does_nothing(setup):
    router, sizer, overlay, sched = setup
    r = dispatch_signal(_signal(SignalType.FLAT),
                        bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=overlay)
    assert r.blocked is False
    assert r.fill is None


def test_flat_closes_long(setup):
    router, sizer, overlay, sched = setup
    dispatch_signal(_signal(SignalType.LONG), bar_close=5_120.0, bar_ts=_ts(),
                    router=router, sizer=sizer,
                    flatten_sched=sched, overlay=overlay)
    r = dispatch_signal(_signal(SignalType.FLAT),
                        bar_close=5_125.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=overlay)
    assert r.fill.side is OrderSide.SELL
    assert r.fill.quantity == 1
    assert router.position(WDO) == 0


def test_flatten_sched_blocks_entry(setup):
    router, sizer, overlay, sched = setup
    # Bus precisa ter algum preço para o flatten funcionar — não importa
    # aqui porque vamos só forçar o block; mas o flatten_market é o caminho
    # legítimo de set_blocked.
    bus = MarketDataBus()
    bus.publish_bar(Bar(WDO, _ts(), _ts(),
                        5_120.0, 5_120.0, 5_120.0, 5_120.0, 1, 1))
    sched_local = FlattenScheduler(
        router=router, instruments={WDO: WDO_SPEC},
        markets={"B3": B3}, bus=bus,
    )
    sched_local.flatten_market("B3", _ts())   # marca B3 como flateado
    r = dispatch_signal(_signal(SignalType.LONG),
                        bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched_local, overlay=overlay)
    assert r.blocked is True
    assert r.block_reason == "flatten_blocked"
    assert r.fill is None
    assert router.position(WDO) == 0


def test_overlay_blocks_max_position(setup):
    router, sizer, _, sched = setup
    overlay = RiskOverlay(
        limits=RiskLimits(aum_brl=100_000.0,
                          max_position_per_asset={WDO: 1}),
        instruments={WDO: WDO_SPEC},
        get_position=lambda t: router.position(t),
    )
    # 1ª entrada: passa.
    dispatch_signal(_signal(SignalType.LONG), bar_close=5_120.0, bar_ts=_ts(),
                    router=router, sizer=sizer,
                    flatten_sched=sched, overlay=overlay)
    assert router.position(WDO) == 1
    # 2ª: deveria abrir mais um, mas overlay bloqueia (já no limite).
    r = dispatch_signal(_signal(SignalType.LONG), bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=overlay)
    assert r.blocked is True
    assert r.block_reason == "max_position"
    assert router.position(WDO) == 1   # inalterada


def test_overlay_blocks_after_drawdown_kill(setup):
    router, sizer, _, sched = setup
    overlay = RiskOverlay(
        limits=RiskLimits(aum_brl=100_000.0, max_drawdown_daily_pct=0.01),
        instruments={WDO: WDO_SPEC},
        get_position=lambda t: router.position(t),
    )
    # Simula loss que aciona kill switch.
    from execution.base import Fill
    overlay.update_fill(
        Fill(order_id="x", ticker=WDO, side=OrderSide.SELL, quantity=1,
             price=5_120.0, timestamp=_ts(), strategy_id="x"),
        realized_pnl=-2_000.0,
    )
    r = dispatch_signal(_signal(SignalType.LONG),
                        bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=overlay)
    assert r.blocked is True
    assert r.block_reason == "max_drawdown"


def test_overlay_optional(setup):
    """Sem overlay (None), apenas flatten_sched é checado."""
    router, sizer, _, sched = setup
    r = dispatch_signal(_signal(SignalType.LONG),
                        bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=None)
    assert r.blocked is False
    assert r.fill is not None


def test_no_flatten_no_overlay(setup):
    """Sem nenhuma trava, dispatch despacha direto."""
    router, sizer, _, _ = setup
    r = dispatch_signal(_signal(SignalType.LONG),
                        bar_close=5_120.0, bar_ts=_ts(),
                        router=router, sizer=sizer)
    assert r.blocked is False
    assert r.fill is not None


def test_flat_passes_overlay_even_kill_switched(setup):
    """FLAT sempre passa — fechar posição é seguro mesmo com kill switch."""
    router, sizer, _, sched = setup
    overlay = RiskOverlay(
        limits=RiskLimits(aum_brl=100_000.0, max_drawdown_daily_pct=0.01),
        instruments={WDO: WDO_SPEC},
        get_position=lambda t: router.position(t),
    )
    # Abre posição primeiro.
    dispatch_signal(_signal(SignalType.LONG), bar_close=5_120.0, bar_ts=_ts(),
                    router=router, sizer=sizer,
                    flatten_sched=sched, overlay=overlay)
    # Aciona kill switch.
    from execution.base import Fill
    overlay.update_fill(
        Fill(order_id="x", ticker=WDO, side=OrderSide.SELL, quantity=1,
             price=5_120.0, timestamp=_ts(), strategy_id="x"),
        realized_pnl=-2_000.0,
    )
    # FLAT deve passar mesmo com kill switch armado.
    r = dispatch_signal(_signal(SignalType.FLAT),
                        bar_close=5_125.0, bar_ts=_ts(),
                        router=router, sizer=sizer,
                        flatten_sched=sched, overlay=overlay)
    assert r.blocked is False
    assert r.fill is not None
    assert router.position(WDO) == 0
