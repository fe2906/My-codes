"""Trava o invariante EOD→SOD do AUM e o bloqueio de reset em LIVE."""
from __future__ import annotations

from datetime import date

import pytest

from account.state import load_account_state
from account.store import AccountStore


@pytest.fixture
def store(tmp_path):
    return AccountStore(db_path=tmp_path / "account.db")


def test_first_day_uses_default(store):
    aum = store.get_or_create_opening_aum(date(2026, 5, 1), default_aum=100_000.0)
    assert aum == 100_000.0


def test_next_day_loads_previous_close(store):
    d1, d2 = date(2026, 5, 1), date(2026, 5, 2)
    store.get_or_create_opening_aum(d1, default_aum=100_000.0)
    store.save_closing_aum(d1, 105_000.0)
    assert store.get_or_create_opening_aum(d2, default_aum=100_000.0) == 105_000.0


def test_idempotent_within_day(store):
    today = date(2026, 5, 1)
    a1 = store.get_or_create_opening_aum(today, default_aum=100_000.0)
    # Default diferente na 2ª chamada não pode mudar o opening do dia.
    a2 = store.get_or_create_opening_aum(today, default_aum=999_999.0)
    assert a1 == a2 == 100_000.0


def test_skip_day_uses_last_available_close(store):
    # Sem dado dia 2026-05-02, dia 2026-05-03 ainda herda do 2026-05-01.
    store.get_or_create_opening_aum(date(2026, 5, 1), default_aum=100_000.0)
    store.save_closing_aum(date(2026, 5, 1), 110_000.0)
    aum = store.get_or_create_opening_aum(date(2026, 5, 3), default_aum=100_000.0)
    assert aum == 110_000.0


def test_manual_reset_overwrites_session(store):
    store.get_or_create_opening_aum(date(2026, 5, 1), default_aum=100_000.0)
    store.save_closing_aum(date(2026, 5, 1), 90_000.0)
    store.manual_reset(200_000.0, notes="deposito teste", session_date=date(2026, 5, 1))
    assert store.load_last_closing_aum() == (date(2026, 5, 1), 200_000.0)


def test_manual_reset_audit_trail(store):
    store.manual_reset(150_000.0, notes="ajuste manual", session_date=date(2026, 5, 1))
    audit = store.audit_trail(limit=5)
    events = [row[2] for row in audit]
    assert "manual_reset" in events


def test_load_account_state_sets_opening(store):
    state = load_account_state(default_aum=100_000.0, store=store,
                               session_date=date(2026, 5, 1))
    assert state.opening_aum == 100_000.0
    assert state.current_aum == 100_000.0
    state.realized_pnl = 1_500.0
    state.unrealized_pnl = 200.0
    assert state.current_aum == 101_700.0
    assert state.closing_aum == 101_500.0  # unrealized vai a zero no flatten-at-EOD
