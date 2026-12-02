"""Helpers de calendário/timezone — exatidão é crítica para o flatten-at-EOD."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

mcal = pytest.importorskip("pandas_market_calendars")

from config.markets import (  # noqa: E402
    default_markets,
    flatten_time_utc,
    is_trading_day,
    load_markets,
    previous_trading_day,
    session_close_utc,
    session_date,
    session_window_utc,
)


def test_load_markets_yaml_has_b3_and_xnas():
    markets = default_markets()
    assert "B3" in markets and "XNAS" in markets
    assert markets["B3"].currency == "BRL"
    assert markets["XNAS"].currency == "USD"
    assert markets["B3"].timezone == "America/Sao_Paulo"
    assert markets["XNAS"].timezone == "America/New_York"


def test_b3_holiday_tiradentes_2026_is_not_trading():
    b3 = default_markets()["B3"]
    # 21-abr-2026 é feriado nacional (Tiradentes), B3 fechada.
    assert is_trading_day(b3, date(2026, 4, 21)) is False
    # 22-abr-2026 é dia normal de pregão.
    assert is_trading_day(b3, date(2026, 4, 22)) is True


def test_session_window_b3_returns_utc_pair():
    b3 = default_markets()["B3"]
    win = session_window_utc(b3, date(2026, 5, 4))
    assert win is not None
    open_utc, close_utc = win
    assert open_utc.tzinfo is not None
    # B3 futuros (override no markets.yaml): 09:00–18:30 BRT = 12:00–21:30 UTC.
    assert open_utc.hour == 12 and open_utc.minute == 0
    assert close_utc.hour == 21 and close_utc.minute == 30


def test_session_window_xnas_returns_utc_pair():
    xnas = default_markets()["XNAS"]
    win = session_window_utc(xnas, date(2026, 5, 4))
    assert win is not None
    open_utc, close_utc = win
    # 09:30–16:00 NY (EDT em maio) = 13:30–20:00 UTC
    assert open_utc.hour == 13 and open_utc.minute == 30
    assert close_utc.hour == 20 and close_utc.minute == 0


def test_session_window_returns_none_on_holiday():
    b3 = default_markets()["B3"]
    assert session_window_utc(b3, date(2026, 4, 21)) is None
    assert session_close_utc(b3, date(2026, 4, 21)) is None
    assert flatten_time_utc(b3, date(2026, 4, 21), 10) is None


def test_flatten_time_subtracts_minutes():
    """Quando o markets.yaml NÃO tem `flatten_at_local_time`, o flatten é
    `close - minutes_before_close`. Quando TEM (caso atual do B3 com
    override 17:00), o `minutes_before_close` é ignorado em favor do
    horário local fixo."""
    b3 = default_markets()["B3"]
    flatten = flatten_time_utc(b3, date(2026, 5, 4), minutes_before_close=10)
    close = session_close_utc(b3, date(2026, 5, 4))
    assert flatten is not None and close is not None
    if b3.flatten_at_local_time:
        # 17:00 BRT = 20:00 UTC, close 18:30 BRT = 21:30 UTC. Δ = 90min.
        assert (close - flatten).total_seconds() == 90 * 60
    else:
        assert (close - flatten).total_seconds() == 600


def test_session_date_uses_local_tz():
    """22:00 UTC = 19:00 BRT (mesmo dia local). Próximo dia UTC ≠ próximo
    dia BRT só se cruzar 03:00 BRT — verificamos os dois casos."""
    b3 = default_markets()["B3"]
    # 2026-05-04 22:00 UTC = 19:00 BRT do mesmo dia.
    ts = datetime(2026, 5, 4, 22, 0, tzinfo=timezone.utc)
    assert session_date(b3, ts) == date(2026, 5, 4)
    # 2026-05-05 02:00 UTC = 23:00 BRT do dia anterior.
    ts2 = datetime(2026, 5, 5, 2, 0, tzinfo=timezone.utc)
    assert session_date(b3, ts2) == date(2026, 5, 4)
    # 2026-05-05 04:00 UTC = 01:00 BRT — virou o dia local.
    ts3 = datetime(2026, 5, 5, 4, 0, tzinfo=timezone.utc)
    assert session_date(b3, ts3) == date(2026, 5, 5)


def test_session_date_naive_rejected():
    b3 = default_markets()["B3"]
    with pytest.raises(ValueError):
        session_date(b3, datetime(2026, 5, 4, 13, 0))  # tz-naive


def test_previous_trading_day_skips_weekend_and_holiday():
    b3 = default_markets()["B3"]
    # 2026-04-22 (qua) → 2026-04-21 é feriado, então 2026-04-20 (seg)
    assert previous_trading_day(b3, date(2026, 4, 22)) == date(2026, 4, 20)
    # 2026-05-04 (seg) → 2026-05-01 é feriado (Dia do Trabalho), 2-3/05 fim
    # de semana, então cai em 30/04 (qui).
    assert previous_trading_day(b3, date(2026, 5, 4)) == date(2026, 4, 30)


def test_load_from_explicit_path(tmp_path):
    p = tmp_path / "m.yaml"
    p.write_text("""
TEST:
  timezone: "UTC"
  calendar: "NASDAQ"
  currency: "USD"
""", encoding="utf-8")
    out = load_markets(p)
    assert "TEST" in out and out["TEST"].currency == "USD"
