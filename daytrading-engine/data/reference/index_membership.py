"""Provider que resolve composição via cache local + Bloomberg.

Política:
- Data estritamente passada → cache. Se ausente, fetch e armazena.
- Data hoje/futura → SEMPRE re-fetch (composição pode mudar intra-dia ou
  ainda não existir). Resultado é gravado no cache (sobrescreve snapshot
  anterior do dia, evitando "fantasmas" de membros que saíram).

Sem provider de cache configurado é impossível — esta classe sempre
recebe um. Se quem chama não quer persistência, usa
`InMemoryMembershipProvider` (membership.py) em vez deste.
"""
from __future__ import annotations

from datetime import date
from typing import Callable

from data.ingestion.feed import BloombergFeed
from data.reference.cache import IndexMembershipCache


class BloombergIndexMembershipProvider:
    def __init__(
        self,
        feed: BloombergFeed,
        cache: IndexMembershipCache,
        today_provider: Callable[[], date] = date.today,
    ) -> None:
        self._feed = feed
        self._cache = cache
        self._today = today_provider

    def get_members(self, index_ticker: str, asof_date: date) -> list[str] | None:
        today = self._today()

        if asof_date >= today:
            # Hoje ou futuro: composição pode mudar; re-fetch sempre.
            members = self._feed.index_members_on(index_ticker, asof_date)
            self._cache.replace_for_date(index_ticker, asof_date, members)
            return [m.ticker for m in members] if members else []

        # Data passada: confia no cache se houver.
        cached = self._cache.get_members(index_ticker, asof_date)
        if cached is not None:
            return [m.ticker for m in cached]

        # Não cacheado → fetch uma vez, persistir.
        members = self._feed.index_members_on(index_ticker, asof_date)
        self._cache.replace_for_date(index_ticker, asof_date, members)
        return [m.ticker for m in members] if members else None

    def refresh(self, index_ticker: str, asof_date: date) -> int:
        """Força re-fetch e armazena. Retorna nº de membros gravados."""
        members = self._feed.index_members_on(index_ticker, asof_date)
        self._cache.replace_for_date(index_ticker, asof_date, members)
        return len(members)
