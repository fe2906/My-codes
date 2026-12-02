"""Walk-forward: gera N janelas, sumariza Sharpe/win rate/drawdown."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

import pytest

duckdb = pytest.importorskip("duckdb")

from analytics.walk_forward import run_walk_forward, summarize
from config.instruments import InstrumentSpec
from data.ingestion.bus import MarketDataBus
from data.ingestion.cache import IntradayCache
from data.ingestion.feed import MockBloombergFeed
from data.ingestion.types import Bar
from strategies.base import Signal, SignalType, Strategy


WDO = "WDOA Curncy"
WDO_SPEC = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)


class NoopStrategy(Strategy):
    @property
    def id(self): return "noop"
    def on_bar(self, bar: Bar) -> Signal | None: return None


def _bar(d: date, m: int, close: float = 100.0) -> Bar:
    ts = datetime.combine(d, time(13, m), tzinfo=timezone.utc)
    return Bar(ticker=WDO, ts_open=ts, ts_close=ts,
               open=close, high=close, low=close, close=close,
               volume=10, num_events=1)


def test_invalid_params_rejected(tmp_path):
    bus = MarketDataBus(); feed = MockBloombergFeed(bus); feed.start()
    cache = IntradayCache(db_path=tmp_path / "c.duckdb")
    with pytest.raises(ValueError):
        run_walk_forward(
            feed=feed, instruments={WDO: WDO_SPEC}, tickers=[WDO],
            start=date(2026, 5, 1), end=date(2026, 5, 10),
            train_days=0, test_days=2, cache=cache,
            strategy_factory=lambda: [NoopStrategy()],
        )


def test_range_too_small_raises(tmp_path):
    bus = MarketDataBus(); feed = MockBloombergFeed(bus); feed.start()
    cache = IntradayCache(db_path=tmp_path / "c.duckdb")
    with pytest.raises(ValueError):
        run_walk_forward(
            feed=feed, instruments={WDO: WDO_SPEC}, tickers=[WDO],
            start=date(2026, 5, 1), end=date(2026, 5, 5),
            train_days=10, test_days=10, cache=cache,
            strategy_factory=lambda: [NoopStrategy()],
        )


def test_walk_forward_generates_n_windows(tmp_path):
    """Range de 10 dias, train=3, test=2, step=2 → 4 janelas (índices 0,2,4,6)."""
    days = [date(2026, 5, 1) + timedelta(days=i) for i in range(10)]
    bars = [_bar(d, m) for d in days for m in range(0, 30, 5)]
    bus = MarketDataBus(); feed = MockBloombergFeed(bus); feed.start()
    feed.seed_historical(WDO, bars)
    cache = IntradayCache(db_path=tmp_path / "c.duckdb")

    windows = run_walk_forward(
        feed=feed, instruments={WDO: WDO_SPEC}, tickers=[WDO],
        start=date(2026, 5, 1), end=date(2026, 5, 11),
        train_days=3, test_days=2, step_days=2, cache=cache,
        strategy_factory=lambda: [NoopStrategy()],
    )
    # 5/1+5 ≤ 5/11; 5/3+5 ≤; 5/5+5 ≤; 5/7+5 > → 3 janelas.
    assert len(windows) == 3
    assert windows[0].train_start == date(2026, 5, 1)
    assert windows[0].test_start == date(2026, 5, 4)
    assert windows[0].test_end == date(2026, 5, 6)


def test_summarize_empty_windows():
    s = summarize([])
    assert s.n_windows == 0
    assert s.sharpe_mean == 0.0


def test_summarize_with_windows(tmp_path):
    """Summary calcula média de Sharpe e contagem."""
    days = [date(2026, 5, 1) + timedelta(days=i) for i in range(8)]
    bars = [_bar(d, m) for d in days for m in range(0, 10, 2)]
    bus = MarketDataBus(); feed = MockBloombergFeed(bus); feed.start()
    feed.seed_historical(WDO, bars)
    cache = IntradayCache(db_path=tmp_path / "c.duckdb")

    windows = run_walk_forward(
        feed=feed, instruments={WDO: WDO_SPEC}, tickers=[WDO],
        start=date(2026, 5, 1), end=date(2026, 5, 9),
        train_days=3, test_days=2, cache=cache,
        strategy_factory=lambda: [NoopStrategy()],
    )
    s = summarize(windows)
    assert s.n_windows == len(windows)
