"""extract_trades + métricas + relatório consolidado."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from analytics.metrics import return_stats, trade_stats
from analytics.report import build_report, render_text_summary
from analytics.trade import Trade, extract_trades
from backtest.result import BacktestResult
from config.instruments import InstrumentSpec
from execution.base import Fill, OrderSide


WDO = "WDOA Curncy"
WDO_SPEC = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)


def _ts(t: int) -> datetime:
    return datetime(2026, 5, 4, 13, 0, tzinfo=timezone.utc) + timedelta(seconds=t)


def _fill(side: OrderSide, qty: int, price: float, t: int,
          sid: str = "x", fees: float = 0.0) -> Fill:
    return Fill(order_id=f"P-{t}", ticker=WDO, side=side, quantity=qty,
                price=price, timestamp=_ts(t), fees=fees, strategy_id=sid)


# ---------- extract_trades ----------

def test_extract_simple_long_round_trip():
    fills = [
        _fill(OrderSide.BUY, 1, 5_120.0, t=0, sid="s1"),
        _fill(OrderSide.SELL, 1, 5_125.0, t=60, sid="s1"),
    ]
    trades = extract_trades(fills, {WDO: 10.0})
    assert len(trades) == 1
    t = trades[0]
    assert t.side == "long"
    assert t.quantity == 1
    assert t.entry_price == 5_120.0 and t.exit_price == 5_125.0
    assert t.pnl == pytest.approx(50.0)   # 5 pts × 10
    assert t.holding_seconds == 60.0
    assert t.is_win


def test_extract_simple_short_round_trip():
    fills = [
        _fill(OrderSide.SELL, 1, 5_120.0, t=0),
        _fill(OrderSide.BUY, 1, 5_115.0, t=60),
    ]
    trades = extract_trades(fills, {WDO: 10.0})
    assert trades[0].side == "short"
    assert trades[0].pnl == pytest.approx(50.0)


def test_extract_pyramid_then_full_close_fifo():
    """3 buys piramidando + 1 sell de 3: gera 3 trades FIFO."""
    fills = [
        _fill(OrderSide.BUY, 1, 100.0, t=0),
        _fill(OrderSide.BUY, 1, 102.0, t=60),
        _fill(OrderSide.BUY, 1, 104.0, t=120),
        _fill(OrderSide.SELL, 3, 110.0, t=180),
    ]
    trades = extract_trades(fills, {WDO: 1.0})
    assert len(trades) == 3
    pnls = [t.pnl for t in trades]
    assert pnls == [10.0, 8.0, 6.0]   # FIFO


def test_extract_partial_close():
    fills = [
        _fill(OrderSide.BUY, 5, 100.0, t=0),
        _fill(OrderSide.SELL, 2, 105.0, t=60),
    ]
    trades = extract_trades(fills, {WDO: 1.0})
    assert len(trades) == 1
    assert trades[0].quantity == 2
    assert trades[0].pnl == pytest.approx(10.0)


def test_extract_position_inversion():
    """BUY 1, SELL 3 — fecha o long e abre short de 2."""
    fills = [
        _fill(OrderSide.BUY, 1, 100.0, t=0),
        _fill(OrderSide.SELL, 3, 105.0, t=60),
        _fill(OrderSide.BUY, 2, 103.0, t=120),     # fecha o short
    ]
    trades = extract_trades(fills, {WDO: 1.0})
    assert len(trades) == 2
    assert trades[0].side == "long"
    assert trades[0].pnl == pytest.approx(5.0)
    assert trades[1].side == "short"
    assert trades[1].quantity == 2
    assert trades[1].pnl == pytest.approx(2 * (105.0 - 103.0))


def test_extract_fees_prorated_partial_close():
    """Entry de 3 (fee=0.6) + 2 sells de tamanho 1 e 2.
    Sell 1: prorata 1/3 de cada lado → fee = 0.2+0.6/2*0 ... vamos só
    verificar invariante: soma de fees ≤ fee_total dos fills."""
    fills = [
        _fill(OrderSide.BUY, 3, 100.0, t=0, fees=0.6),
        _fill(OrderSide.SELL, 1, 102.0, t=60, fees=0.2),
        _fill(OrderSide.SELL, 2, 103.0, t=120, fees=0.4),
    ]
    trades = extract_trades(fills, {WDO: 1.0})
    assert len(trades) == 2
    total_fees = sum(t.fees for t in trades)
    assert total_fees == pytest.approx(0.6 + 0.2 + 0.4)
    # Trade 1: 1 contrato @ 100 → 102 = +2, fees prorata = 0.6×1/3 + 0.2 = 0.4
    assert trades[0].fees == pytest.approx(0.4)
    assert trades[0].pnl == pytest.approx(2.0)
    # Trade 2: 2 contratos @ 100 → 103 = +6, fees prorata = 0.6×2/3 + 0.4 = 0.8
    assert trades[1].fees == pytest.approx(0.8)
    assert trades[1].pnl == pytest.approx(6.0)


def test_extract_strategy_id_from_entry():
    """Trade preserva o strategy_id da ENTRADA, mesmo se exit foi flatten."""
    fills = [
        _fill(OrderSide.BUY, 1, 100.0, t=0, sid="ob_imbalance_v1__WDOA"),
        _fill(OrderSide.SELL, 1, 99.0, t=60, sid="__flatten_eod__"),
    ]
    trades = extract_trades(fills, {WDO: 1.0})
    assert trades[0].strategy_id == "ob_imbalance_v1__WDOA"


def test_extract_multi_ticker_isolated():
    fills = [
        _fill(OrderSide.BUY, 1, 100.0, t=0),
        Fill(order_id="x", ticker="OTHER", side=OrderSide.BUY, quantity=1,
             price=200.0, timestamp=_ts(0), strategy_id="x"),
        _fill(OrderSide.SELL, 1, 105.0, t=60),
    ]
    trades = extract_trades(fills, {WDO: 1.0, "OTHER": 1.0})
    # OTHER permaneceu aberto — não vira trade.
    tickers = {t.ticker for t in trades}
    assert tickers == {WDO}


# ---------- trade_stats ----------

def test_trade_stats_empty():
    s = trade_stats([])
    assert s.n_trades == 0
    assert s.win_rate == 0.0


def _trade(pnl: float, fees: float = 0.0, holding: float = 60.0) -> Trade:
    return Trade(
        ticker=WDO, side="long", quantity=1,
        entry_price=100.0, exit_price=100.0 + pnl,
        entry_ts=_ts(0), exit_ts=_ts(int(holding)),
        pnl=pnl, fees=fees, strategy_id="x",
        holding_seconds=holding,
    )


def test_trade_stats_win_rate_and_pf():
    trades = [_trade(10.0), _trade(20.0), _trade(-5.0), _trade(-15.0), _trade(0.0)]
    s = trade_stats(trades)
    assert s.n_trades == 5
    assert s.n_wins == 2 and s.n_losses == 3   # 0 conta como loss
    assert s.win_rate == pytest.approx(0.4)
    assert s.profit_factor == pytest.approx((10 + 20) / 20)


def test_trade_stats_quartiles_match_known_input():
    trades = [_trade(p) for p in [-10.0, -5.0, 0.0, 5.0, 10.0]]
    s = trade_stats(trades)
    assert s.quartiles[1] == pytest.approx(0.0)   # mediana
    # Q1 entre -10 e -5 → -5.0; Q3 entre 5 e 10 → 5.0 (interpolação linear)
    assert s.quartiles[0] == pytest.approx(-5.0)
    assert s.quartiles[2] == pytest.approx(5.0)


def test_trade_stats_best_worst():
    trades = [_trade(10.0), _trade(-25.0), _trade(7.5)]
    s = trade_stats(trades)
    assert s.best_trade == 10.0
    assert s.worst_trade == -25.0


def test_trade_stats_no_losses_pf_inf():
    trades = [_trade(10.0), _trade(20.0)]
    s = trade_stats(trades)
    assert s.profit_factor == float("inf")


# ---------- return_stats ----------

def test_return_stats_simple():
    daily = {
        date(2026, 5, 1): 1_000.0,
        date(2026, 5, 2): -500.0,
        date(2026, 5, 4): 1_500.0,
    }
    r = return_stats(daily, starting_aum=100_000.0)
    assert r.n_days == 3
    assert r.total_pnl == pytest.approx(2_000.0)
    assert r.final_equity == pytest.approx(102_000.0)
    assert r.sharpe_annual != 0.0


def test_return_stats_zero_std_yields_zero_sharpe():
    daily = {date(2026, 5, 1): 100.0, date(2026, 5, 2): 100.0}
    r = return_stats(daily, starting_aum=100_000.0)
    assert r.sharpe_annual == 0.0


def test_max_drawdown_calculated():
    daily = {
        date(2026, 5, 1): 1_000.0,
        date(2026, 5, 2): -2_000.0,
        date(2026, 5, 4): -500.0,
        date(2026, 5, 5): 3_000.0,
    }
    r = return_stats(daily, starting_aum=100_000.0)
    # Equity: 100k → 101k → 99k → 98.5k → 101.5k.
    # Peak = 101k. Min após = 98.5k. Max DD = 98.5k - 101k = -2.5k.
    assert r.max_drawdown == pytest.approx(-2_500.0)


def test_return_stats_invalid_aum():
    with pytest.raises(ValueError):
        return_stats({date(2026, 5, 1): 100.0}, starting_aum=0.0)


# ---------- build_report ----------

def test_build_report_end_to_end():
    fills = [
        _fill(OrderSide.BUY, 1, 5_120.0, t=0, sid="ob_v1"),
        _fill(OrderSide.SELL, 1, 5_125.0, t=60, sid="ob_v1"),   # win
        _fill(OrderSide.BUY, 1, 5_125.0, t=120, sid="ob_v1"),
        _fill(OrderSide.SELL, 1, 5_120.0, t=180, sid="__flatten_eod__"),  # loss
    ]
    result = BacktestResult(
        fills=fills,
        realized_by_day={date(2026, 5, 4): 0.0},   # net 0 (50-50)
        fees_by_day={},
        starting_aum=100_000.0,
    )
    report = build_report(result, {WDO: WDO_SPEC})
    assert len(report.trades) == 2
    assert report.overall_trades.n_trades == 2
    assert report.overall_trades.win_rate == 0.5
    # Por estratégia: só "ob_v1" (flatten é mecanismo).
    assert len(report.by_strategy) == 1
    assert report.by_strategy[0].strategy_id == "ob_v1"
    assert report.by_strategy[0].n_trades == 2


def test_render_text_summary_runs():
    """Smoke do render — não valida formato exato, só que produz string."""
    fills = [
        _fill(OrderSide.BUY, 1, 100.0, t=0, sid="s1"),
        _fill(OrderSide.SELL, 1, 105.0, t=60, sid="s1"),
    ]
    result = BacktestResult(
        fills=fills,
        realized_by_day={date(2026, 5, 4): 5.0},
        starting_aum=100_000.0,
    )
    report = build_report(result, {WDO: WDO_SPEC})
    txt = render_text_summary(report)
    assert "RELATÓRIO" in txt
    assert "Sharpe" in txt
    assert "Win rate" in txt
