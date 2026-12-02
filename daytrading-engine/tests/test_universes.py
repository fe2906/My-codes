"""Universos: estáticos retornam lista fixa; dinâmicos consultam provider."""
from __future__ import annotations

from datetime import date

import pytest

yaml = pytest.importorskip("yaml")

from config.universes import (  # noqa: E402
    IndexMembersUniverse,
    StaticUniverse,
    Universe,
    default_universes_static_only,
    load_universes,
)
from data.reference.membership import InMemoryMembershipProvider  # noqa: E402


def test_static_universe_returns_fixed_list_regardless_of_date():
    u = StaticUniverse(_name="x", _market="B3",
                       _members=("WDOA Curncy", "XBA Index"))
    assert u.members_on(date(2026, 1, 1)) == ["WDOA Curncy", "XBA Index"]
    assert u.members_on(date(2099, 12, 31)) == ["WDOA Curncy", "XBA Index"]


def test_index_universe_consults_provider():
    provider = InMemoryMembershipProvider()
    provider.seed("IBX Index", date(2026, 5, 4),
                  ["PETR4 BS Equity", "VALE3 BS Equity", "ITUB4 BS Equity"])
    u = IndexMembersUniverse(
        name="ibx_100", market="B3",
        index_bbg_ticker="IBX Index", provider=provider,
    )
    members = u.members_on(date(2026, 5, 4))
    assert "PETR4 BS Equity" in members
    assert len(members) == 3


def test_index_universe_without_provider_is_empty():
    u = IndexMembersUniverse(
        name="ibx_100", market="B3",
        index_bbg_ticker="IBX Index", provider=None,
    )
    assert u.members_on(date(2026, 5, 4)) == []


def test_index_universe_uncached_date_is_empty():
    provider = InMemoryMembershipProvider()
    provider.seed("IBX Index", date(2026, 5, 4), ["PETR4 BS Equity"])
    u = IndexMembersUniverse(
        name="ibx_100", market="B3",
        index_bbg_ticker="IBX Index", provider=provider,
    )
    # Data não cacheada → []
    assert u.members_on(date(2026, 5, 5)) == []


def test_load_universes_yaml_returns_correct_types():
    universes = load_universes()
    assert "futures_br" in universes
    assert "ibx_100" in universes
    assert "ndx_100" in universes
    assert isinstance(universes["futures_br"], StaticUniverse)
    assert isinstance(universes["ibx_100"], IndexMembersUniverse)
    assert isinstance(universes["ndx_100"], IndexMembersUniverse)


def test_static_universe_has_minis_b3():
    u = load_universes()["futures_br"]
    assert u.market == "B3"
    members = u.members_on(date(2026, 5, 4))
    assert set(members) == {"WDOA Curncy", "XBA Index"}


def test_index_universes_carry_correct_market_and_ticker():
    universes = load_universes()
    ibx = universes["ibx_100"]
    ndx = universes["ndx_100"]
    assert isinstance(ibx, IndexMembersUniverse)
    assert isinstance(ndx, IndexMembersUniverse)
    assert ibx.market == "B3" and ibx.index_bbg_ticker == "IBX Index"
    assert ndx.market == "XNAS" and ndx.index_bbg_ticker == "NDX Index"


def test_load_with_provider_injects_into_dynamic_universes():
    provider = InMemoryMembershipProvider()
    provider.seed("IBX Index", date(2026, 5, 4),
                  ["PETR4 BS Equity", "VALE3 BS Equity"])
    provider.seed("NDX Index", date(2026, 5, 4),
                  ["AAPL US Equity", "MSFT US Equity"])
    universes = load_universes(membership_provider=provider)
    assert universes["ibx_100"].members_on(date(2026, 5, 4)) == [
        "PETR4 BS Equity", "VALE3 BS Equity"
    ]
    assert universes["ndx_100"].members_on(date(2026, 5, 4)) == [
        "AAPL US Equity", "MSFT US Equity"
    ]


def test_load_explicit_path_with_unknown_type(tmp_path):
    p = tmp_path / "u.yaml"
    p.write_text("""
universes:
  bogus:
    type: "magic"
    market: "B3"
""", encoding="utf-8")
    with pytest.raises(ValueError):
        load_universes(p)


def test_default_static_only_drops_dynamic_universes():
    out = default_universes_static_only()
    assert "futures_br" in out
    assert "ibx_100" not in out
    assert "ndx_100" not in out


def test_universe_is_abstract():
    with pytest.raises(TypeError):
        Universe()  # ABC, não instanciável
