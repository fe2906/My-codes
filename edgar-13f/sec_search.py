"""Busca na SEC: gestoras (CIK) por nome parcial, tickers → empresa, etc.

Duas fontes:
1. EDGAR full-text search (https://efts.sec.gov/LATEST/search-index)
   — busca em filings; filtrando por forms=13F-HR retorna só gestoras.
2. company_tickers.json (https://www.sec.gov/files/company_tickers.json)
   — mapeia ticker → empresa (10-K filers; útil para resolver 'NVDA' → 'NVIDIA CORP').

Ambas têm cache local em disco com TTL configurável.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import requests

EDGAR_FULLTEXT = "https://efts.sec.gov/LATEST/search-index"
COMPANY_TICKERS = "https://www.sec.gov/files/company_tickers.json"
CACHE_TTL_SECONDS = 7 * 24 * 3600  # 7 dias


@dataclass
class ManagerHit:
    cik: str
    name: str               # display_names principal
    last_filed: str | None  # YYYY-MM-DD da hit mais recente
    n_hits: int             # quantas hits de 13F-HR

    def slug_suggestion(self) -> str:
        # Heurística: pega 2-3 primeiras palavras significativas em lowercase
        words = [
            w for w in self.name.lower().replace(",", " ").split()
            if w not in {"the", "llc", "lp", "inc", "ltd", "co", "corp",
                         "&", "and", "company", "group", "management",
                         "capital", "advisors", "associates", "partners"}
        ]
        return "_".join(words[:2]) if words else self.name.lower().replace(" ", "_")


@dataclass
class TickerHit:
    ticker: str
    cik: str
    title: str


def _cache_path(cache_dir: Path, name: str) -> Path:
    return cache_dir / name


def _cache_read(path: Path) -> dict | None:
    if not path.exists():
        return None
    if time.time() - path.stat().st_mtime > CACHE_TTL_SECONDS:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _cache_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _http_get(url: str, params: dict | None, user_agent: str) -> bytes:
    resp = requests.get(
        url, params=params, timeout=30,
        headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
    )
    resp.raise_for_status()
    return resp.content


def search_managers(
    query: str, user_agent: str, cache_dir: Path, limit: int = 20
) -> list[ManagerHit]:
    """Busca CIKs de gestoras com 13F-HR cujo nome contém `query`.

    Usa EDGAR full-text search filtrando por forms=13F-HR. Agrupa por CIK e
    retorna lista ordenada por número de hits desc.
    """
    query = query.strip()
    if not query:
        return []

    cache_key = f"mgr_search_{query.lower().replace(' ', '_')}.json"
    cache_file = _cache_path(cache_dir, cache_key)
    cached = _cache_read(cache_file)
    if cached:
        return [ManagerHit(**h) for h in cached["hits"]]

    params = {"q": f'"{query}"', "forms": "13F-HR"}
    raw = _http_get(EDGAR_FULLTEXT, params, user_agent)
    data = json.loads(raw)

    by_cik: dict[str, dict] = {}
    for hit in data.get("hits", {}).get("hits", []):
        src = hit.get("_source", {})
        ciks = src.get("ciks") or []
        display = src.get("display_names") or []
        filed = src.get("file_date")
        for cik, name in zip(ciks, display):
            entry = by_cik.setdefault(cik, {
                "cik": cik.lstrip("0") or "0",
                "name": name,
                "last_filed": filed,
                "n_hits": 0,
            })
            entry["n_hits"] += 1
            if filed and (entry["last_filed"] is None or filed > entry["last_filed"]):
                entry["last_filed"] = filed
            # display_names pode vir com sufixo " (CIK 0001234567)" — limpar
            if "(CIK" in name:
                entry["name"] = name.split(" (CIK")[0].strip()

    hits = sorted(by_cik.values(), key=lambda x: x["n_hits"], reverse=True)[:limit]
    _cache_write(cache_file, {"hits": hits})
    return [ManagerHit(**h) for h in hits]


def load_company_tickers(user_agent: str, cache_dir: Path) -> dict[str, TickerHit]:
    """Baixa (e cacheia) o mapa ticker → empresa publicado pela SEC.

    Retorna dict {ticker_upper: TickerHit}.
    """
    cache_file = _cache_path(cache_dir, "company_tickers.json")
    data: dict | None = _cache_read(cache_file)
    if data is None:
        raw = _http_get(COMPANY_TICKERS, None, user_agent)
        data = json.loads(raw)
        _cache_write(cache_file, data)

    out: dict[str, TickerHit] = {}
    for entry in data.values():
        ticker = str(entry["ticker"]).upper()
        out[ticker] = TickerHit(
            ticker=ticker,
            cik=str(entry["cik_str"]),
            title=str(entry["title"]),
        )
    return out


def search_company_by_query(
    query: str, tickers_map: dict[str, TickerHit], limit: int = 15
) -> list[TickerHit]:
    """Procura empresa por ticker exato ou por substring no `title`."""
    q = query.strip().upper()
    if not q:
        return []
    out: list[TickerHit] = []
    # Match exato no ticker primeiro
    if q in tickers_map:
        out.append(tickers_map[q])
    # Match por substring no nome (excluindo o já adicionado)
    seen = {h.cik for h in out}
    for h in tickers_map.values():
        if h.cik in seen:
            continue
        if q in h.title.upper() or q in h.ticker:
            out.append(h)
            seen.add(h.cik)
            if len(out) >= limit:
                break
    return out
