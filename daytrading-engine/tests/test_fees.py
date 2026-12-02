"""Modelos de custo: B3 futuros (R$/contrato), B3 ações (% nocional),
US ações (USD/share com cap), e resolução de fee model por mercado."""
from __future__ import annotations

import pytest

from execution.fees import (
    B3EquityFeeModel,
    B3FuturesFeeModel,
    FeeModel,
    USEquityFeeModel,
    ZeroFeeModel,
    fee_model_from_config,
)


def test_zero_fee_always_zero():
    m = ZeroFeeModel()
    assert m.compute_fee(qty=10, price=100.0, point_value=1.0) == 0.0
    assert m.compute_fee(qty=-1, price=5_120.0, point_value=10.0) == 0.0


def test_b3_futures_per_contract():
    wdo = B3FuturesFeeModel(brl_per_contract=0.12)
    win = B3FuturesFeeModel(brl_per_contract=0.16)
    assert wdo.compute_fee(qty=1, price=5_120.0, point_value=10.0) == pytest.approx(0.12)
    assert win.compute_fee(qty=5, price=130_000.0, point_value=0.20) == pytest.approx(0.80)
    # Sinal não importa: fee é por contrato em valor absoluto.
    assert wdo.compute_fee(qty=-3, price=5_120.0, point_value=10.0) == pytest.approx(0.36)


def test_b3_equity_pct_of_notional():
    m = B3EquityFeeModel(pct_of_notional=0.00025)  # 0.025%
    # PETR4 100 shares @ R$ 32.50 → notional 3250 → fee 0.8125
    assert m.compute_fee(qty=100, price=32.50, point_value=1.0) == pytest.approx(0.8125)
    # Maior nocional, fee proporcionalmente maior.
    fee_big = m.compute_fee(qty=10_000, price=100.0, point_value=1.0)
    assert fee_big == pytest.approx(0.00025 * 1_000_000)  # = 250


def test_us_equity_per_share_under_cap():
    m = USEquityFeeModel(usd_per_share=0.0020, cap_pct_notional=0.01)
    # 100 shares @ $50 → per_share 0.20, cap 50 → per_share manda
    assert m.compute_fee(qty=100, price=50.0, point_value=1.0) == pytest.approx(0.20)


def test_us_equity_cap_kicks_in_at_low_prices():
    m = USEquityFeeModel(usd_per_share=0.0020, cap_pct_notional=0.01)
    # 100 shares @ $0.10 → per_share 0.20, cap 0.10 → cap manda
    assert m.compute_fee(qty=100, price=0.10, point_value=1.0) == pytest.approx(0.10)


def test_negative_params_rejected():
    with pytest.raises(ValueError):
        B3FuturesFeeModel(brl_per_contract=-0.5)
    with pytest.raises(ValueError):
        B3EquityFeeModel(pct_of_notional=-0.001)
    with pytest.raises(ValueError):
        USEquityFeeModel(usd_per_share=-0.001, cap_pct_notional=0.01)


def test_factory_resolves_known_types():
    m1 = fee_model_from_config({"type": "zero"})
    assert isinstance(m1, ZeroFeeModel)
    m2 = fee_model_from_config({"type": "b3_futures", "brl_per_contract": 0.12})
    assert isinstance(m2, B3FuturesFeeModel)
    m3 = fee_model_from_config({"type": "b3_equity", "pct_of_notional": 0.00025})
    assert isinstance(m3, B3EquityFeeModel)
    m4 = fee_model_from_config({"type": "us_equity",
                                "usd_per_share": 0.002, "cap_pct_notional": 0.01})
    assert isinstance(m4, USEquityFeeModel)


def test_factory_none_returns_zero():
    assert isinstance(fee_model_from_config(None), ZeroFeeModel)


def test_factory_unknown_type_raises():
    with pytest.raises(ValueError):
        fee_model_from_config({"type": "bogus"})


# ---------- integração: instrument override vs market default ----------

def test_market_default_is_used_when_instrument_has_no_override(tmp_path):
    pytest.importorskip("yaml")
    pytest.importorskip("pandas_market_calendars")
    pytest.importorskip("duckdb")

    from datetime import date, datetime, time, timezone

    from backtest.engine import Backtester, BacktestConfig
    from config.instruments import InstrumentSpec
    from config.markets import MarketSpec
    from data.ingestion.bus import MarketDataBus
    from data.ingestion.cache import IntradayCache
    from data.ingestion.feed import MockBloombergFeed
    from data.ingestion.types import Bar
    from strategies.base import Signal, SignalType, Strategy

    # Mercado com default 0.025% nocional (ações BR).
    fake_market = MarketSpec(
        code="B3", timezone="America/Sao_Paulo", calendar="BMF", currency="BRL",
        default_fee_model_config={"type": "b3_equity", "pct_of_notional": 0.00025},
    )
    # Instrumento SEM override.
    spec = InstrumentSpec(
        bbg_ticker="PETR4 BS Equity", contract_code_prefix="PETR4",
        market="B3", point_value=1.0, tick_size_points=0.01,
        margin_pct_daytrade=0.20, flatten_before_close_min=10,
        fee_model_config=None,  # → cai no default do market
    )

    d = date(2026, 5, 4)
    bars = [
        Bar(ticker="PETR4 BS Equity",
            ts_open=datetime.combine(d, time(13, 30), tzinfo=timezone.utc),
            ts_close=datetime.combine(d, time(13, 31), tzinfo=timezone.utc),
            open=32.0, high=32.0, low=32.0, close=32.0, volume=10, num_events=1),
        Bar(ticker="PETR4 BS Equity",
            ts_open=datetime.combine(d, time(13, 31), tzinfo=timezone.utc),
            ts_close=datetime.combine(d, time(13, 32), tzinfo=timezone.utc),
            open=33.0, high=33.0, low=33.0, close=33.0, volume=10, num_events=1),
    ]
    feed = MockBloombergFeed(MarketDataBus())
    feed.start()
    feed.seed_historical("PETR4 BS Equity", bars)

    class S(Strategy):
        @property
        def id(self): return "s"
        def on_bar(self, bar):
            if bar.close == 32.0:
                return Signal("s", bar.ts_open, bar.ticker, SignalType.LONG)
            if bar.close == 33.0:
                return Signal("s", bar.ts_open, bar.ticker, SignalType.FLAT)
            return None

    bt = Backtester(
        feed, {"PETR4 BS Equity": spec}, [S()],
        cache=IntradayCache(db_path=tmp_path / "c.duckdb"),
        markets={"B3": fake_market},
    )
    r = bt.run(["PETR4 BS Equity"],
               start=datetime.combine(d, time(13, 30), tzinfo=timezone.utc),
               end=datetime.combine(d, time(13, 33), tzinfo=timezone.utc),
               config=BacktestConfig(starting_aum=100_000.0))

    # 2 fills, fee = 0.025% × notional cada
    # fill 1: 1 × 32 = 32 → 0.008
    # fill 2: 1 × 33 = 33 → 0.00825
    assert r.total_fees == pytest.approx(0.008 + 0.00825)
    assert r.gross_pnl == pytest.approx(1.0)  # +R$1 por share, 1 share
