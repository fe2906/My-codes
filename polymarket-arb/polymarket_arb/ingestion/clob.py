"""Client da CLOB API — order books (sem auth para leitura)."""

from __future__ import annotations

from typing import Any

import httpx
from loguru import logger

from polymarket_arb.config import CLOB_BASE, DEFAULT_SETTINGS, Settings
from polymarket_arb.models import OrderBook


class ClobClient:
    def __init__(self, settings: Settings = DEFAULT_SETTINGS, client: httpx.Client | None = None):
        self.settings = settings
        self._client = client or httpx.Client(
            base_url=CLOB_BASE,
            timeout=settings.http_timeout,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ClobClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def fetch_book(self, token_id: str) -> OrderBook | None:
        try:
            resp = self._client.get("/book", params={"token_id": token_id})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("CLOB book falhou p/ {}: {}", token_id, exc)
            return None
        return OrderBook.from_clob(resp.json())

    BATCH_SIZE = 250

    def fetch_books(self, token_ids: list[str]) -> dict[str, OrderBook]:
        """Busca múltiplos books via endpoint batch /books, em lotes.

        Faz fallback p/ requisições unitárias só no lote que falhar.
        """
        token_ids = [t for t in token_ids if t]
        if not token_ids:
            return {}

        out: dict[str, OrderBook] = {}
        for start in range(0, len(token_ids), self.BATCH_SIZE):
            chunk = token_ids[start : start + self.BATCH_SIZE]
            out.update(self._fetch_books_chunk(chunk))
            logger.debug("CLOB books: {}/{}", len(out), len(token_ids))
        return out

    def _fetch_books_chunk(self, chunk: list[str]) -> dict[str, OrderBook]:
        try:
            payload: list[dict[str, str]] = [{"token_id": t} for t in chunk]
            resp = self._client.post("/books", json=payload)
            resp.raise_for_status()
            data: list[dict[str, Any]] = resp.json()
            books = {
                str(b.get("asset_id")): OrderBook.from_clob(b) for b in data if b.get("asset_id")
            }
            if books:
                return books
        except httpx.HTTPError as exc:
            logger.debug("CLOB /books batch falhou ({}), usando unitário no lote", exc)

        out: dict[str, OrderBook] = {}
        for t in chunk:
            book = self.fetch_book(t)
            if book is not None:
                out[t] = book
        return out
