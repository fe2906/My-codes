"""RiskOverlay — limites duros: max position, drawdown, loss streak, vol breaker."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from config.instruments import InstrumentSpec
from data.ingestion.types import Bar
from execution.base import Fill, OrderSide
from risk.overlay import (
    BlockReason,
    OverlayDecision,
    RiskLimits,
    RiskOverlay,
)
from strategies.base import Signal, SignalType


WDO = "WDOA Curncy"
WDO_SPEC = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
)


def _ts(s: str = "2026-05-04T13:30:00") -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _signal(side: SignalType, ticker: str = WDO) -> Signal:
    return Signal(strategy_id="x", timestamp=_ts(),
                  target_ticker=ticker, signal=side)


def _fill(ticker: str, side: OrderSide, qty: int = 1, price: float = 5_120.0) -> Fill:
    return Fill(order_id="P-1", ticker=ticker, side=side, quantity=qty,
                price=price, timestamp=_ts(), strategy_id="x")


def _make(limits: RiskLimits, position_map=None) -> RiskOverlay:
    pos: dict[str, int] = position_map or {}
    return RiskOverlay(
        limits=limits, instruments={WDO: WDO_SPEC},
        get_position=lambda t: pos.get(t, 0),
    )


# ---------- ALLOW path ----------

def test_flat_signal_always_allowed():
    o = _make(RiskLimits(aum_brl=100_000.0))
    assert o.evaluate(_signal(SignalType.FLAT)).decision is OverlayDecision.ALLOW


def test_no_limits_set_allows_long():
    o = _make(RiskLimits(aum_brl=100_000.0))
    assert o.evaluate(_signal(SignalType.LONG)).decision is OverlayDecision.ALLOW


# ---------- max position ----------

def test_max_position_blocks_long_at_limit():
    pos = {WDO: 5}
    o = _make(
        RiskLimits(aum_brl=100_000.0, max_position_per_asset={WDO: 5}),
        position_map=pos,
    )
    r = o.evaluate(_signal(SignalType.LONG))
    assert r.decision is OverlayDecision.BLOCK
    assert r.reason.code == "max_position"


def test_max_position_blocks_short_at_negative_limit():
    pos = {WDO: -5}
    o = _make(
        RiskLimits(aum_brl=100_000.0, max_position_per_asset={WDO: 5}),
        position_map=pos,
    )
    assert o.evaluate(_signal(SignalType.SHORT)).decision is OverlayDecision.BLOCK


def test_max_position_allows_below_limit():
    pos = {WDO: 3}
    o = _make(
        RiskLimits(aum_brl=100_000.0, max_position_per_asset={WDO: 5}),
        position_map=pos,
    )
    assert o.evaluate(_signal(SignalType.LONG)).decision is OverlayDecision.ALLOW


def test_max_position_unset_for_ticker_passes():
    pos = {WDO: 100}
    o = _make(
        RiskLimits(aum_brl=100_000.0, max_position_per_asset={"OTHER": 5}),
        position_map=pos,
    )
    assert o.evaluate(_signal(SignalType.LONG)).decision is OverlayDecision.ALLOW


# ---------- drawdown kill switch ----------

def test_drawdown_kill_blocks_subsequent_signals():
    # AUM 100k, max DD 2% = R$ 2.000.
    o = _make(RiskLimits(aum_brl=100_000.0, max_drawdown_daily_pct=0.02))
    assert not o.is_kill_switched
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-2_500.0)
    assert o.is_kill_switched
    r = o.evaluate(_signal(SignalType.LONG))
    assert r.decision is OverlayDecision.BLOCK
    assert r.reason.code == "max_drawdown"


def test_drawdown_below_threshold_does_not_kill():
    o = _make(RiskLimits(aum_brl=100_000.0, max_drawdown_daily_pct=0.02))
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-1_500.0)  # 1.5%
    assert not o.is_kill_switched


def test_reset_session_re_arms_kill_switch():
    o = _make(RiskLimits(aum_brl=100_000.0, max_drawdown_daily_pct=0.02))
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-2_500.0)
    assert o.is_kill_switched
    o.reset_session(date(2026, 5, 5))
    assert not o.is_kill_switched
    assert o.realized_pnl_today == 0.0


# ---------- loss streak ----------

def test_loss_streak_kill_after_n_consecutive():
    o = _make(RiskLimits(aum_brl=100_000.0, max_consecutive_losing_trades=3))
    for _ in range(2):
        o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-100.0)
    assert not o.is_kill_switched
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-50.0)
    assert o.is_kill_switched
    assert o.kill_reason.code == "loss_streak"


def test_winning_trade_resets_loss_streak():
    o = _make(RiskLimits(aum_brl=100_000.0, max_consecutive_losing_trades=3))
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-100.0)
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-100.0)
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=+200.0)  # win!
    assert o.consecutive_losses == 0
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-50.0)
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-30.0)
    assert not o.is_kill_switched   # streak resetou


def test_zero_pnl_neither_increments_nor_resets():
    """P&L exatamente zero (e.g. flatten EOD ao mesmo preço) não conta
    como win nem loss."""
    o = _make(RiskLimits(aum_brl=100_000.0, max_consecutive_losing_trades=3))
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-100.0)
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=0.0)
    assert o.consecutive_losses == 1   # P&L zero ignorado


# ---------- vol circuit breaker ----------

def test_vol_breaker_blocks_when_recent_vol_spikes():
    o = _make(RiskLimits(
        aum_brl=100_000.0,
        vol_circuit_breaker_window_min=10,
        vol_circuit_breaker_multiplier=2.0,
    ))
    # 40 bars com vol muito baixa
    p = 100.0
    for i in range(40):
        p += 0.001 if i % 2 == 0 else -0.001
        o.update_bar(Bar(WDO, _ts(), _ts(), p, p, p, p, 1, 1))
    # 10 bars (= window) com vol ~1000x maior
    for i in range(10):
        p += 1.0 if i % 2 == 0 else -1.0
        o.update_bar(Bar(WDO, _ts(), _ts(), p, p, p, p, 1, 1))
    r = o.evaluate(_signal(SignalType.LONG))
    assert r.decision is OverlayDecision.BLOCK
    assert r.reason.code == "vol_circuit_breaker"


def test_vol_breaker_inactive_without_history():
    o = _make(RiskLimits(
        aum_brl=100_000.0,
        vol_circuit_breaker_window_min=10,
        vol_circuit_breaker_multiplier=2.0,
    ))
    # poucas observações — não dispara
    p = 100.0
    for i in range(5):
        p += 0.01
        o.update_bar(Bar(WDO, _ts(), _ts(), p, p, p, p, 1, 1))
    assert o.evaluate(_signal(SignalType.LONG)).decision is OverlayDecision.ALLOW


# ---------- killswitch ordering: drawdown ANTES de max position ----------

def test_kill_switch_takes_precedence_over_max_position():
    """Mesmo com posição abaixo do limite, drawdown kill bloqueia."""
    pos = {WDO: 0}
    o = _make(
        RiskLimits(
            aum_brl=100_000.0,
            max_drawdown_daily_pct=0.01,
            max_position_per_asset={WDO: 100},
        ),
        position_map=pos,
    )
    o.update_fill(_fill(WDO, OrderSide.SELL), realized_pnl=-2_000.0)
    assert o.is_kill_switched
    r = o.evaluate(_signal(SignalType.LONG))
    assert r.decision is OverlayDecision.BLOCK
    assert r.reason.code == "max_drawdown"
