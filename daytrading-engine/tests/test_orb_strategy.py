"""ORB: range building, breakout LONG/SHORT, stop, target, sessão nova."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar
from strategies.base import SignalType
from strategies.orb import OpenRangeBreakoutStrategy


WDO = "WDOA Curncy"


def _ts(t: int) -> datetime:
    """t segundos a partir das 12:00 UTC (open B3 futuros = 09:00 BRT)."""
    return datetime(2026, 5, 4, 12, 0, tzinfo=timezone.utc) + timedelta(seconds=t)


def _bar(close: float, t_secs: int, *, high: float | None = None,
         low: float | None = None) -> Bar:
    h = high if high is not None else close
    l = low if low is not None else close
    ts = _ts(t_secs)
    return Bar(ticker=WDO, ts_open=ts, ts_close=ts,
               open=close, high=h, low=l, close=close,
               volume=10, num_events=1)


def _make(**overrides):
    params = dict(
        ticker=WDO, range_minutes=10,    # range curto pra teste rápido
        target_multiple=1.5,
        stop_at_opposite_range=True,
        max_trades_per_day=1,
    )
    params.update(overrides)
    s = OpenRangeBreakoutStrategy(**params)
    s.bind(MarketDataBus())
    return s


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        OpenRangeBreakoutStrategy(ticker=WDO, range_minutes=0)
    with pytest.raises(ValueError):
        OpenRangeBreakoutStrategy(ticker=WDO, target_multiple=-1)
    with pytest.raises(ValueError):
        OpenRangeBreakoutStrategy(ticker=WDO, max_trades_per_day=0)


def test_no_signal_during_range_window():
    s = _make()
    # Bars dentro dos primeiros 10 minutos.
    out = []
    for sec in range(0, 600, 60):
        sig = s.on_bar(_bar(5_120.0 + sec/60, sec))
        if sig is not None:
            out.append(sig)
    assert out == []


def test_long_breakout_after_range():
    s = _make()
    # Range: 10 bars de 1 min cobrindo 5_120 a 5_130
    for m in range(10):
        s.on_bar(_bar(5_120.0 + m, m * 60, high=5_120.0 + m, low=5_120.0 + m))
    # Bar fora do range, close acima do high (5_129) → LONG
    sig = s.on_bar(_bar(5_135.0, 660))
    assert sig is not None and sig.signal is SignalType.LONG
    assert sig.features_triggered["reason"] == "breakout"
    assert sig.features_triggered["range_high"] == 5_129.0
    assert sig.features_triggered["range_low"] == 5_120.0


def test_short_breakout_after_range():
    s = _make()
    for m in range(10):
        s.on_bar(_bar(5_120.0 + m, m * 60, high=5_120.0 + m, low=5_120.0 + m))
    sig = s.on_bar(_bar(5_115.0, 660))
    assert sig is not None and sig.signal is SignalType.SHORT


def test_no_breakout_inside_range_holds_position():
    s = _make()
    for m in range(10):
        s.on_bar(_bar(5_120.0 + m, m * 60, high=5_120.0 + m, low=5_120.0 + m))
    # Bar dentro do range → None
    sig = s.on_bar(_bar(5_125.0, 660))
    assert sig is None


def test_stop_on_opposite_after_long():
    s = _make()
    for m in range(10):
        s.on_bar(_bar(5_120.0 + m, m * 60, high=5_120.0 + m, low=5_120.0 + m))
    # Entrada LONG
    s.on_bar(_bar(5_135.0, 660))
    # Bar com low cruzando range_low (5_120) → stop FLAT
    stop = s.on_bar(_bar(5_125.0, 720, high=5_125.0, low=5_119.0))
    assert stop is not None and stop.signal is SignalType.FLAT
    assert stop.features_triggered["reason"] == "stop"


def test_target_take_after_long():
    s = _make(target_multiple=1.0)   # target = 1× amplitude
    for m in range(10):
        s.on_bar(_bar(5_120.0 + m, m * 60, high=5_120.0 + m, low=5_120.0 + m))
    # range_high=5_129, range_low=5_120, amp=9
    # entry @ 5_135 (close), target = 5_135 + 1.0×9 = 5_144
    s.on_bar(_bar(5_135.0, 660))
    # Bar com high atingindo target.
    take = s.on_bar(_bar(5_140.0, 720, high=5_145.0, low=5_135.0))
    assert take is not None and take.signal is SignalType.FLAT
    assert take.features_triggered["reason"] == "target"


def test_max_trades_per_day_limit():
    s = _make(max_trades_per_day=1)
    for m in range(10):
        s.on_bar(_bar(5_120.0 + m, m * 60, high=5_120.0 + m, low=5_120.0 + m))
    # 1ª entrada
    s.on_bar(_bar(5_135.0, 660))
    # FLAT por stop
    s.on_bar(_bar(5_125.0, 720, high=5_125.0, low=5_119.0))
    # Tentativa de 2ª entrada — bloqueada.
    again = s.on_bar(_bar(5_136.0, 780))
    assert again is None


def test_session_reset_via_on_session_end():
    s = _make()
    for m in range(10):
        s.on_bar(_bar(5_120.0 + m, m * 60, high=5_120.0 + m, low=5_120.0 + m))
    s.on_bar(_bar(5_135.0, 660))
    s.on_session_end(date(2026, 5, 4))
    # Próximo bar em sessão nova: estado limpo, range refeito
    sig = s.on_bar(_bar(5_135.0, 660))
    # Ainda em range (primeiros 10min da nova sessão) — sem signal
    assert sig is None


def test_other_ticker_ignored():
    s = _make()
    bar = Bar(ticker="OTHER", ts_open=_ts(0), ts_close=_ts(0),
              open=100.0, high=100.0, low=100.0, close=100.0,
              volume=10, num_events=1)
    assert s.on_bar(bar) is None


def test_holiday_returns_none():
    """Em feriado B3, session_window_utc retorna None — strategy não opera."""
    s = _make()
    # 2026-05-01 é feriado B3 (Dia do Trabalho)
    holiday_ts = datetime(2026, 5, 1, 13, 0, tzinfo=timezone.utc)
    bar = Bar(ticker=WDO, ts_open=holiday_ts, ts_close=holiday_ts,
              open=5_120.0, high=5_120.0, low=5_120.0, close=5_120.0,
              volume=10, num_events=1)
    assert s.on_bar(bar) is None
