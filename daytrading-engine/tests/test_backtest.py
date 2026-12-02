"""Backtester event-driven: round-trip, flatten-at-EOD, determinismo, P&L."""
from __future__ import annotations

from datetime import date, datetime, time, timezone

import pytest

duckdb = pytest.importorskip("duckdb")

from backtest.engine import Backtester, BacktestConfig, FLATTEN_STRATEGY_ID  # noqa: E402
from backtest.sizer import FixedContractSizer  # noqa: E402
from config.instruments import InstrumentSpec  # noqa: E402
from data.ingestion.bus import MarketDataBus  # noqa: E402
from data.ingestion.cache import IntradayCache  # noqa: E402
from data.ingestion.feed import MockBloombergFeed  # noqa: E402
from data.ingestion.types import Bar  # noqa: E402
from strategies.base import Signal, SignalType, Strategy  # noqa: E402


WDO = "WDOA Curncy"
WIN = "XBA Index"

WDO_SPEC = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
    fee_model_config={"type": "b3_futures", "brl_per_contract": 0.12},
)
WIN_SPEC = InstrumentSpec(
    bbg_ticker=WIN, contract_code_prefix="WIN", market="B3",
    point_value=0.20, tick_size_points=5.0,
    margin_pct_daytrade=0.18, flatten_before_close_min=10,
    fee_model_config={"type": "b3_futures", "brl_per_contract": 0.16},
)
# Versões zero-fee para testar lógica de P&L isolada de custos.
WDO_SPEC_ZERO_FEE = InstrumentSpec(
    bbg_ticker=WDO, contract_code_prefix="WDO", market="B3",
    point_value=10.0, tick_size_points=0.5,
    margin_pct_daytrade=0.135, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)
WIN_SPEC_ZERO_FEE = InstrumentSpec(
    bbg_ticker=WIN, contract_code_prefix="WIN", market="B3",
    point_value=0.20, tick_size_points=5.0,
    margin_pct_daytrade=0.18, flatten_before_close_min=10,
    fee_model_config={"type": "zero"},
)


def _utc(d: date, h: int, m: int) -> datetime:
    return datetime.combine(d, time(h, m), tzinfo=timezone.utc)


def _bar(ticker: str, d: date, hour: int, minute: int, close: float) -> Bar:
    ts = _utc(d, hour, minute)
    return Bar(
        ticker=ticker, ts_open=ts, ts_close=ts,
        open=close, high=close, low=close, close=close,
        volume=10, num_events=1,
    )


@pytest.fixture
def feed_factory(tmp_path):
    def _build(seed: dict[str, list[Bar]]) -> MockBloombergFeed:
        bus = MarketDataBus()
        feed = MockBloombergFeed(bus)
        feed.start()
        for ticker, bars in seed.items():
            feed.seed_historical(ticker, bars)
        return feed
    return _build


@pytest.fixture
def cache(tmp_path):
    return IntradayCache(db_path=tmp_path / "intraday.duckdb")


# ---------- estratégias mock ----------
class ScriptedStrategy(Strategy):
    """Emite sinais determinísticos por timestamp."""

    def __init__(self, sid: str, target_ticker: str,
                 script: dict[datetime, SignalType]) -> None:
        self._id = sid
        self._target = target_ticker
        self._script = dict(script)

    @property
    def id(self) -> str:
        return self._id

    def on_bar(self, bar: Bar) -> Signal | None:
        if bar.ticker != self._target:
            return None
        action = self._script.get(bar.ts_open)
        if action is None:
            return None
        return Signal(strategy_id=self._id, timestamp=bar.ts_open,
                      target_ticker=self._target, signal=action)


class NoSignalStrategy(Strategy):
    @property
    def id(self) -> str: return "noop"
    def on_bar(self, bar): return None


# ---------- testes ----------
def test_no_signals_yields_no_fills(feed_factory, cache):
    bars = [_bar(WDO, date(2026, 5, 4), 13, m, 5_120.0 + m) for m in range(30, 35)]
    feed = feed_factory({WDO: bars})

    bt = Backtester(feed, {WDO: WDO_SPEC}, [NoSignalStrategy()], cache=cache)
    result = bt.run([WDO],
                    start=_utc(date(2026, 5, 4), 13, 30),
                    end=_utc(date(2026, 5, 4), 13, 36),
                    config=BacktestConfig(starting_aum=100_000.0))

    assert result.num_fills == 0
    assert result.total_pnl == 0.0
    assert result.final_position == {}


def test_round_trip_pnl_in_brl(feed_factory, cache):
    """LONG ao close de 5120, FLAT ao close de 5125 → +5 pts × 10 R$ = +50 gross.
    Fee 0.12/contrato × 2 fills = 0.24. Net = 49.76."""
    d = date(2026, 5, 4)
    bars = [
        _bar(WDO, d, 13, 30, 5_120.0),  # entry
        _bar(WDO, d, 13, 31, 5_122.0),
        _bar(WDO, d, 13, 32, 5_125.0),  # exit
    ]
    feed = feed_factory({WDO: bars})

    script = {
        _utc(d, 13, 30): SignalType.LONG,
        _utc(d, 13, 32): SignalType.FLAT,
    }
    strat = ScriptedStrategy("test_v1", WDO, script)

    bt = Backtester(feed, {WDO: WDO_SPEC}, [strat], cache=cache)
    result = bt.run([WDO],
                    start=_utc(d, 13, 30),
                    end=_utc(d, 13, 33),
                    config=BacktestConfig(starting_aum=100_000.0))

    assert result.num_fills == 2
    assert result.gross_pnl == pytest.approx(50.0)
    assert result.total_fees == pytest.approx(0.24)
    assert result.total_pnl == pytest.approx(49.76)
    assert result.final_position == {}
    assert result.realized_by_strategy["test_v1"] == pytest.approx(50.0)
    assert result.fees_by_strategy["test_v1"] == pytest.approx(0.24)


def test_short_round_trip_pnl(feed_factory, cache):
    """SHORT ao close de 5120, FLAT ao close de 5118 → +2 pts × 10 = +20 gross."""
    d = date(2026, 5, 4)
    bars = [
        _bar(WDO, d, 13, 30, 5_120.0),
        _bar(WDO, d, 13, 31, 5_118.0),
    ]
    feed = feed_factory({WDO: bars})

    script = {
        _utc(d, 13, 30): SignalType.SHORT,
        _utc(d, 13, 31): SignalType.FLAT,
    }
    bt = Backtester(feed, {WDO: WDO_SPEC_ZERO_FEE},
                    [ScriptedStrategy("short_v1", WDO, script)], cache=cache)
    r = bt.run([WDO], _utc(d, 13, 30), _utc(d, 13, 32),
               BacktestConfig(starting_aum=100_000.0))
    assert r.total_pnl == pytest.approx(20.0)
    assert r.total_fees == 0.0
    assert r.final_position == {}


def test_flatten_at_eod_when_strategy_forgets(feed_factory, cache):
    """Estratégia abre LONG, nunca emite FLAT. Motor zera no virar do dia."""
    d1, d2 = date(2026, 5, 4), date(2026, 5, 5)
    bars = [
        _bar(WDO, d1, 13, 30, 5_120.0),
        _bar(WDO, d1, 17, 50, 5_130.0),  # último bar do dia 1
        _bar(WDO, d2, 13, 30, 5_140.0),  # virou o dia
    ]
    feed = feed_factory({WDO: bars})

    script = {_utc(d1, 13, 30): SignalType.LONG}
    bt = Backtester(feed, {WDO: WDO_SPEC},
                    [ScriptedStrategy("forgetful", WDO, script)], cache=cache)
    r = bt.run([WDO], _utc(d1, 13, 30), _utc(d2, 13, 31),
               BacktestConfig(starting_aum=100_000.0))

    # 1 entrada + 1 flatten EOD do d1 (auto) → 2 fills
    assert r.num_fills == 2
    flatten_fill = r.fills[-1]
    assert flatten_fill.strategy_id == FLATTEN_STRATEGY_ID
    # P&L do d1: (5130 - 5120) × 10 = +100
    assert r.realized_by_day[d1] == pytest.approx(100.0)
    assert r.final_position == {}


def test_no_open_position_at_end(feed_factory, cache):
    """Mesmo que último signal seja LONG sem FLAT, motor zera ao final."""
    d = date(2026, 5, 4)
    bars = [_bar(WDO, d, 13, 30 + m, 5_120.0 + m) for m in range(5)]
    feed = feed_factory({WDO: bars})

    script = {_utc(d, 13, 30): SignalType.LONG}
    bt = Backtester(feed, {WDO: WDO_SPEC},
                    [ScriptedStrategy("v1", WDO, script)], cache=cache)
    r = bt.run([WDO], _utc(d, 13, 30), _utc(d, 13, 35),
               BacktestConfig(starting_aum=100_000.0))

    assert r.final_position == {}


def test_determinism_same_input_same_output(feed_factory, tmp_path):
    """Rodar duas vezes com mesma config produz mesmo P&L e mesmos fills."""
    d = date(2026, 5, 4)
    bars = [_bar(WDO, d, 13, 30 + m, 5_120.0 + m) for m in range(0, 6)]
    script = {_utc(d, 13, 30): SignalType.LONG, _utc(d, 13, 33): SignalType.FLAT}

    def run_once(label: str):
        feed = feed_factory({WDO: bars})
        cache = IntradayCache(db_path=tmp_path / f"intraday-{label}.duckdb")
        bt = Backtester(feed, {WDO: WDO_SPEC},
                        [ScriptedStrategy("v1", WDO, script)], cache=cache)
        return bt.run([WDO], _utc(d, 13, 30), _utc(d, 13, 36),
                      BacktestConfig(starting_aum=100_000.0))

    r1, r2 = run_once("a"), run_once("b")
    assert r1.total_pnl == r2.total_pnl
    assert [f.price for f in r1.fills] == [f.price for f in r2.fills]
    assert [f.quantity for f in r1.fills] == [f.quantity for f in r2.fills]


def test_multi_strategy_attribution(feed_factory, cache):
    """Duas estratégias em tickers distintos: P&L (gross) e fees atribuídos."""
    d = date(2026, 5, 4)
    wdo_bars = [_bar(WDO, d, 13, 30, 5_120.0), _bar(WDO, d, 13, 31, 5_125.0)]
    win_bars = [_bar(WIN, d, 13, 30, 130_000.0), _bar(WIN, d, 13, 31, 129_950.0)]
    feed = feed_factory({WDO: wdo_bars, WIN: win_bars})

    s_wdo = ScriptedStrategy("wdo_v1", WDO,
                             {_utc(d, 13, 30): SignalType.LONG,
                              _utc(d, 13, 31): SignalType.FLAT})
    s_win = ScriptedStrategy("win_v1", WIN,
                             {_utc(d, 13, 30): SignalType.SHORT,
                              _utc(d, 13, 31): SignalType.FLAT})

    bt = Backtester(feed, {WDO: WDO_SPEC, WIN: WIN_SPEC},
                    [s_wdo, s_win], cache=cache)
    r = bt.run([WDO, WIN], _utc(d, 13, 30), _utc(d, 13, 32),
               BacktestConfig(starting_aum=100_000.0))

    assert r.realized_by_strategy["wdo_v1"] == pytest.approx(50.0)   # +5 × 10
    assert r.realized_by_strategy["win_v1"] == pytest.approx(10.0)   # +50 × 0.20
    assert r.gross_pnl == pytest.approx(60.0)
    # Fees: WDO 0.12 × 2 fills + WIN 0.16 × 2 fills = 0.24 + 0.32 = 0.56
    assert r.fees_by_strategy["wdo_v1"] == pytest.approx(0.24)
    assert r.fees_by_strategy["win_v1"] == pytest.approx(0.32)
    assert r.total_pnl == pytest.approx(60.0 - 0.56)


def test_unknown_ticker_raises(feed_factory, cache):
    feed = feed_factory({WDO: []})
    bt = Backtester(feed, {WDO: WDO_SPEC}, [NoSignalStrategy()], cache=cache)
    with pytest.raises(KeyError):
        bt.run(["UNKNOWN Curncy"],
               _utc(date(2026, 5, 4), 13, 30),
               _utc(date(2026, 5, 4), 13, 31),
               BacktestConfig(starting_aum=100_000.0))


def test_equity_curve_is_cumulative(feed_factory, cache):
    """Equity curve em dois dias: começa em starting_aum + soma diária."""
    d1, d2 = date(2026, 5, 4), date(2026, 5, 5)
    bars = [
        _bar(WDO, d1, 13, 30, 5_120.0),
        _bar(WDO, d1, 13, 31, 5_125.0),
        _bar(WDO, d1, 17, 50, 5_125.0),
        _bar(WDO, d2, 13, 30, 5_140.0),
        _bar(WDO, d2, 13, 31, 5_135.0),
    ]
    feed = feed_factory({WDO: bars})

    script = {
        _utc(d1, 13, 30): SignalType.LONG,
        _utc(d1, 13, 31): SignalType.FLAT,
        _utc(d2, 13, 30): SignalType.SHORT,
        _utc(d2, 13, 31): SignalType.FLAT,
    }
    bt = Backtester(feed, {WDO: WDO_SPEC_ZERO_FEE},
                    [ScriptedStrategy("v1", WDO, script)], cache=cache)
    r = bt.run([WDO], _utc(d1, 13, 30), _utc(d2, 13, 32),
               BacktestConfig(starting_aum=100_000.0))

    curve = r.equity_curve()
    # d1: +5 pts × 10 = +50  → 100_050   (zero fees neste teste)
    # d2: +5 pts × 10 = +50  → 100_100
    assert curve == [(d1, pytest.approx(100_050.0)), (d2, pytest.approx(100_100.0))]
    assert r.ending_aum == pytest.approx(100_100.0)
