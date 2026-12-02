"""Cache + Provider de composição de índice. Regras críticas:
- data passada → cache; sem cache → fetch uma vez.
- data atual/futura → sempre re-fetch (snapshot pode mudar).
- replace_for_date elimina membros antigos (sem fantasmas)."""
from __future__ import annotations

from datetime import date

import pytest

duckdb = pytest.importorskip("duckdb")

from data.ingestion.bus import MarketDataBus  # noqa: E402
from data.ingestion.feed import MockBloombergFeed  # noqa: E402
from data.reference.cache import IndexMembershipCache  # noqa: E402
from data.reference.index_membership import (  # noqa: E402
    BloombergIndexMembershipProvider,
)
from data.reference.types import IndexMember  # noqa: E402


# ---------- Cache ----------

@pytest.fixture
def cache(tmp_path):
    return IndexMembershipCache(db_path=tmp_path / "ref.duckdb")


def test_cache_empty_returns_none(cache):
    assert cache.get_members("IBX Index", date(2026, 5, 4)) is None
    assert cache.is_cached("IBX Index", date(2026, 5, 4)) is False


def test_cache_store_and_retrieve(cache):
    members = [
        IndexMember(ticker="PETR4 BZ Equity", weight_pct=8.4),
        IndexMember(ticker="VALE3 BZ Equity", weight_pct=7.9),
    ]
    cache.replace_for_date("IBX Index", date(2026, 5, 4), members)
    assert cache.is_cached("IBX Index", date(2026, 5, 4))
    out = cache.get_members("IBX Index", date(2026, 5, 4))
    assert out is not None and len(out) == 2
    # Ordem por weight_pct DESC.
    assert out[0].ticker == "PETR4 BZ Equity"


def test_cache_replace_drops_phantoms(cache):
    """Se um membro sai do índice, ele não pode reaparecer no segundo snapshot."""
    d = date(2026, 5, 4)
    cache.replace_for_date("IBX Index", d, [
        IndexMember("OLD1 BZ Equity", 5.0),
        IndexMember("OLD2 BZ Equity", 3.0),
    ])
    cache.replace_for_date("IBX Index", d, [
        IndexMember("NEW1 BZ Equity", 4.0),
    ])
    out = cache.get_members("IBX Index", d)
    assert {m.ticker for m in out} == {"NEW1 BZ Equity"}


def test_cache_isolates_dates(cache):
    cache.replace_for_date("IBX Index", date(2026, 5, 4),
                           [IndexMember("A BZ Equity", 1.0)])
    cache.replace_for_date("IBX Index", date(2026, 5, 5),
                           [IndexMember("B BZ Equity", 1.0)])
    assert cache.get_members("IBX Index", date(2026, 5, 4))[0].ticker == "A BZ Equity"
    assert cache.get_members("IBX Index", date(2026, 5, 5))[0].ticker == "B BZ Equity"


def test_cache_isolates_indices(cache):
    cache.replace_for_date("IBX Index", date(2026, 5, 4),
                           [IndexMember("PETR4 BZ Equity", 1.0)])
    cache.replace_for_date("NDX Index", date(2026, 5, 4),
                           [IndexMember("AAPL UW Equity", 1.0)])
    ibx = cache.get_members("IBX Index", date(2026, 5, 4))
    ndx = cache.get_members("NDX Index", date(2026, 5, 4))
    assert ibx[0].ticker == "PETR4 BZ Equity"
    assert ndx[0].ticker == "AAPL UW Equity"


# ---------- Provider ----------

class CountingFeed(MockBloombergFeed):
    def __init__(self) -> None:
        super().__init__(MarketDataBus())
        self.member_calls: list[tuple[str, date]] = []

    def index_members_on(self, index_ticker, asof_date):
        self.member_calls.append((index_ticker, asof_date))
        return super().index_members_on(index_ticker, asof_date)


@pytest.fixture
def feed():
    f = CountingFeed()
    f.start()
    return f


def test_provider_past_date_uses_cache_after_first_fetch(cache, feed):
    """Data passada: primeira chamada fetch, segunda do cache."""
    asof = date(2026, 4, 28)
    feed.seed_index_members(
        "IBX Index", asof,
        [IndexMember("PETR4 BZ Equity", 8.4), IndexMember("VALE3 BZ Equity", 7.9)],
    )
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: date(2026, 5, 4),
    )

    out1 = provider.get_members("IBX Index", asof)
    assert set(out1) == {"PETR4 BZ Equity", "VALE3 BZ Equity"}
    assert len(feed.member_calls) == 1

    out2 = provider.get_members("IBX Index", asof)
    assert set(out2) == set(out1)
    assert len(feed.member_calls) == 1, "data passada cacheada não deve refetch"


def test_provider_today_always_refetches(cache, feed):
    today = date(2026, 5, 4)
    feed.seed_index_members(
        "IBX Index", today,
        [IndexMember("PETR4 BZ Equity", 8.4)],
    )
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: today,
    )

    provider.get_members("IBX Index", today)
    provider.get_members("IBX Index", today)
    assert len(feed.member_calls) == 2, "hoje precisa re-fetch (snapshot muda)"


def test_provider_uncached_past_date_fetches_then_caches(cache, feed):
    asof = date(2026, 4, 28)
    feed.seed_index_members("IBX Index", asof,
                            [IndexMember("PETR4 BZ Equity", 8.4)])
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: date(2026, 5, 4),
    )
    provider.get_members("IBX Index", asof)
    assert cache.is_cached("IBX Index", asof)


def test_provider_returns_none_when_uncached_and_feed_empty(cache, feed):
    """Distinção sutil: data passada sem cache E feed vazio retorna None
    (sinaliza ausência genuína), enquanto hoje/futuro retorna [] (vazio)."""
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: date(2026, 5, 4),
    )
    assert provider.get_members("IBX Index", date(2026, 4, 28)) is None


def test_provider_today_with_no_seed_returns_empty(cache, feed):
    today = date(2026, 5, 4)
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: today,
    )
    out = provider.get_members("IBX Index", today)
    assert out == []


def test_provider_refresh_forces_fetch(cache, feed):
    asof = date(2026, 4, 28)
    feed.seed_index_members("IBX Index", asof,
                            [IndexMember("PETR4 BZ Equity", 8.4)])
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: date(2026, 5, 4),
    )
    provider.get_members("IBX Index", asof)  # cacheado
    feed.member_calls.clear()
    n = provider.refresh("IBX Index", asof)
    assert n == 1
    assert len(feed.member_calls) == 1


def test_provider_replaces_cache_on_today_refetch(cache, feed):
    """Se a composição mudou entre dois pedidos no mesmo dia, o cache reflete."""
    today = date(2026, 5, 4)
    feed.seed_index_members("IBX Index", today,
                            [IndexMember("OLD BZ Equity", 5.0)])
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: today,
    )
    out1 = provider.get_members("IBX Index", today)
    assert out1 == ["OLD BZ Equity"]

    # Bloomberg retorna composição diferente no segundo fetch.
    feed.seed_index_members("IBX Index", today,
                            [IndexMember("NEW BZ Equity", 6.0)])
    out2 = provider.get_members("IBX Index", today)
    assert out2 == ["NEW BZ Equity"]
    cached = cache.get_members("IBX Index", today)
    assert {m.ticker for m in cached} == {"NEW BZ Equity"}


# ---------- Integração com Universe ----------

def test_index_universe_resolves_via_real_provider(cache, feed):
    from config.universes import IndexMembersUniverse

    asof = date(2026, 4, 28)
    feed.seed_index_members(
        "IBX Index", asof,
        [IndexMember("PETR4 BZ Equity", 8.4),
         IndexMember("VALE3 BZ Equity", 7.9),
         IndexMember("ITUB4 BZ Equity", 6.5)],
    )
    provider = BloombergIndexMembershipProvider(
        feed, cache, today_provider=lambda: date(2026, 5, 4),
    )
    universe = IndexMembersUniverse(
        name="ibx_100", market="B3",
        index_bbg_ticker="IBX Index", provider=provider,
    )
    members = universe.members_on(asof)
    assert len(members) == 3
    assert "PETR4 BZ Equity" in members
