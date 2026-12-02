"""Client da Gamma API — metadados de eventos e mercados (sem auth, read-only)."""

from __future__ import annotations

from typing import Any

import httpx
from loguru import logger

from polymarket_arb.config import DEFAULT_SETTINGS, GAMMA_BASE, Settings
from polymarket_arb.models import Event, Market


class GammaClient:
    def __init__(self, settings: Settings = DEFAULT_SETTINGS, client: httpx.Client | None = None):
        self.settings = settings
        self._client = client or httpx.Client(
            base_url=GAMMA_BASE,
            timeout=settings.http_timeout,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> GammaClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        resp = self._client.get(path, params=params)
        resp.raise_for_status()
        return resp.json()

    def fetch_events(
        self,
        *,
        limit: int = 100,
        max_pages: int = 20,
        order: str = "volume",
    ) -> list[Event]:
        """Eventos abertos, paginando por volume decrescente.

        Eventos negRisk carregam vários mercados mutuamente exclusivos —
        alvo principal da arbitragem de partição.
        """
        events: list[Event] = []
        for page in range(max_pages):
            batch = self._get(
                "/events",
                {
                    "closed": "false",
                    "limit": limit,
                    "offset": page * limit,
                    "order": order,
                    "ascending": "false",
                },
            )
            if not batch:
                break
            for raw in batch:
                ev = Event.from_gamma(raw)
                if self._event_passes(ev):
                    events.append(ev)
            if len(batch) < limit:
                break
        logger.info("Gamma: {} eventos após filtro de universo", len(events))
        return events

    def _event_passes(self, ev: Event) -> bool:
        s = self.settings
        if ev.liquidity < s.min_liquidity:
            return False
        if ev.volume < s.min_volume:
            return False
        return bool(ev.markets)

    def fetch_market(self, market_id: str) -> Market:
        raw = self._get(f"/markets/{market_id}", {})
        return Market.from_gamma(raw)
