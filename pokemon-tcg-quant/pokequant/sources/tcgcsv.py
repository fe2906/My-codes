# -*- coding: utf-8 -*-
"""
BACKBONE GRATIS: tcgcsv.com

Espelha o catalogo e os precos do TCGplayer para Pokemon (categoria 3) e - o mais
importante - mantem um ARQUIVO HISTORICO DIARIO desde 2024-02-08 (.7z), o que
permite reconstruir series temporais reais (o proprio TCGplayer nao expoe historico).

Responsabilidades:
  sync_catalog()      -> coleccoes + cartas + raridade + datas + tamanho do set
  sync_today_prices() -> snapshot de preco de hoje (todas as coleccoes)
  backfill_history()  -> baixa arquivos .7z historicos e popula price_history

Estrutura da API (JSON publico, sem auth):
  /tcgplayer/categories
  /tcgplayer/{cat}/groups                    -> coleccoes (groupId, name, publishedOn)
  /tcgplayer/{cat}/{groupId}/products        -> cartas (productId, name, extendedData)
  /tcgplayer/{cat}/{groupId}/prices          -> precos (productId, subTypeName, ...)
Arquivo: /archive/tcgplayer/prices-YYYY-MM-DD.ppmd.7z
         extrai para  YYYY-MM-DD/{cat}/{groupId}/prices
"""
from __future__ import annotations

import io
import os
import re
import json
import logging
import tempfile
import datetime as dt

from .. import config, db
from ..http import get_json, get_bytes

log = logging.getLogger("pokequant.tcgcsv")
CAT = config.TCGCSV_POKEMON_CATEGORY_ID


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _clean(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def _norm_date(v: str | None) -> str | None:
    """publishedOn vem como '2024-02-08T00:00:00' ou similar -> YYYY-MM-DD."""
    if not v:
        return None
    return str(v)[:10]


def _extended(product: dict, key: str) -> str | None:
    for e in product.get("extendedData") or []:
        if (e.get("name") or "").lower() == key.lower():
            return e.get("value")
    return None


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Catalogo
# --------------------------------------------------------------------------- #
def fetch_groups() -> list[dict]:
    data = get_json(f"{config.TCGCSV_BASE}/{CAT}/groups")
    if not data:
        return []
    return data.get("results", data) if isinstance(data, dict) else data


def fetch_products(group_id: int) -> list[dict]:
    data = get_json(f"{config.TCGCSV_BASE}/{CAT}/{group_id}/products")
    if not data:
        return []
    return data.get("results", data) if isinstance(data, dict) else data


def fetch_prices(group_id: int) -> list[dict]:
    data = get_json(f"{config.TCGCSV_BASE}/{CAT}/{group_id}/prices")
    if not data:
        return []
    return data.get("results", data) if isinstance(data, dict) else data


def sync_catalog() -> dict:
    """Sincroniza coleccoes + cartas. Retorna contagem."""
    today = dt.date.today().isoformat()
    groups = fetch_groups()
    log.info("tcgcsv: %d coleccoes de Pokemon", len(groups))
    n_sets = n_cards = 0
    with db.connect() as conn:
        for g in groups:
            gid = int(g["groupId"])
            products = fetch_products(gid)
            db.upsert_set(conn, {
                "set_id": gid,
                "name": g.get("name"),
                "abbreviation": g.get("abbreviation"),
                "release_date": _norm_date(g.get("publishedOn")),
                "is_supplemental": int(bool(g.get("isSupplemental"))),
                "card_count": len(products),
                "updated_at": today,
            })
            n_sets += 1
            for p in products:
                db.upsert_card(conn, {
                    "card_id": int(p["productId"]),
                    "name": p.get("name"),
                    "clean_name": _clean(p.get("cleanName") or p.get("name")),
                    "set_id": gid,
                    "number": _extended(p, "Number"),
                    "rarity": _extended(p, "Rarity"),
                    "card_type": _extended(p, "Card Type"),
                    "image_url": p.get("imageUrl"),
                    "url": p.get("url"),
                    "first_seen": today,
                    "last_updated": today,
                })
                n_cards += 1
            if n_sets % 25 == 0:
                conn.commit()
                log.info("  ... %d coleccoes / %d cartas", n_sets, n_cards)
    log.info("tcgcsv catalogo: %d coleccoes, %d cartas", n_sets, n_cards)
    return {"sets": n_sets, "cards": n_cards}


# --------------------------------------------------------------------------- #
# Precos (snapshot de hoje)
# --------------------------------------------------------------------------- #
def _price_rows_for_group(group_id: int, date: str,
                          prices: list[dict] | None = None) -> list[dict]:
    prices = prices if prices is not None else fetch_prices(group_id)
    rows = []
    for pr in prices:
        pid = pr.get("productId")
        if pid is None:
            continue
        rows.append({
            "card_id": int(pid),
            "source": "tcgplayer",
            "variant": pr.get("subTypeName") or "Normal",
            "date": date,
            "low": _f(pr.get("lowPrice")),
            "mid": _f(pr.get("midPrice")),
            "high": _f(pr.get("highPrice")),
            "market": _f(pr.get("marketPrice")),
            "direct_low": _f(pr.get("directLowPrice")),
        })
    return rows


def sync_today_prices() -> int:
    """Grava o snapshot de preco de hoje para todas as coleccoes."""
    today = dt.date.today().isoformat()
    groups = fetch_groups()
    total = 0
    with db.connect() as conn:
        for i, g in enumerate(groups, 1):
            gid = int(g["groupId"])
            rows = _price_rows_for_group(gid, today)
            if rows:
                db.insert_prices(conn, rows)
                total += len(rows)
            if i % 25 == 0:
                conn.commit()
                log.info("  ... precos de %d/%d coleccoes (%d linhas)",
                         i, len(groups), total)
    log.info("tcgcsv precos de hoje: %d linhas", total)
    return total


# --------------------------------------------------------------------------- #
# Backfill historico (arquivos .7z)
# --------------------------------------------------------------------------- #
def _archive_dates(step_days: int) -> list[str]:
    """Datas a baixar do arquivo, do inicio ate hoje, de step_days em step_days."""
    start = dt.date.fromisoformat(config.TCGCSV_ARCHIVE_START)
    end = dt.date.today()
    out, d = [], start
    while d <= end:
        out.append(d.isoformat())
        d += dt.timedelta(days=step_days)
    return out


def _is_pokemon_price(name: str) -> bool:
    """Confere se o caminho e {date}/{CAT}/{groupId}/prices (categoria exata)."""
    parts = name.replace("\\", "/").split("/")
    return (len(parts) >= 4 and parts[-1] == "prices"
            and parts[-3] == str(CAT))


def _parse_archive(content: bytes, date: str) -> list[dict]:
    """Extrai o .7z em memoria e retorna as linhas de preco da categoria Pokemon.

    Le apenas os arquivos da categoria Pokemon (nao carrega todos os jogos na RAM).
    """
    try:
        import py7zr
    except ImportError:
        log.error("py7zr nao instalado: 'pip install py7zr' para o backfill historico")
        raise
    # py7zr 1.x extrai para disco (sem API de leitura em memoria). Extraimos
    # apenas os arquivos de preco da categoria Pokemon para um tempdir.
    with py7zr.SevenZipFile(io.BytesIO(content), mode="r") as z:
        names = [n for n in z.getnames() if _is_pokemon_price(n)]
    if not names:
        return []
    rows: list[dict] = []
    with tempfile.TemporaryDirectory() as td:
        with py7zr.SevenZipFile(io.BytesIO(content), mode="r") as z:
            z.extract(path=td, targets=names)
        for name in names:
            fp = os.path.join(td, *name.replace("\\", "/").split("/"))
            if not os.path.exists(fp):
                continue
            try:
                with open(fp, "rb") as fh:
                    payload = json.loads(fh.read().decode("utf-8", errors="ignore"))
            except (ValueError, OSError):
                continue
            prices = payload.get("results", payload) if isinstance(payload, dict) else payload
            rows.extend(_price_rows_for_group(0, date, prices=prices))
    return rows


def backfill_history(step_days: int = 7, max_snapshots: int | None = None) -> int:
    """
    Baixa snapshots historicos (default: 1 por semana). ~130 arquivos p/ cobrir
    fev/2024 -> hoje. Cada arquivo tem alguns MB. Idempotente (INSERT OR REPLACE).
    """
    dates = _archive_dates(step_days)
    if max_snapshots:
        dates = dates[-max_snapshots:]
    log.info("Backfill: %d snapshots (passo=%dd)", len(dates), step_days)
    total = 0
    with db.connect() as conn:
        have = {r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM price_history").fetchall()}
        for i, date in enumerate(dates, 1):
            if date in have:
                continue
            url = f"{config.TCGCSV_ARCHIVE}/prices-{date}.ppmd.7z"
            content = get_bytes(url, sleep=0.5)
            if not content:
                log.warning("sem arquivo p/ %s (pulando)", date)
                continue
            try:
                rows = _parse_archive(content, date)
            except ImportError:
                break
            if rows:
                db.insert_prices(conn, rows)
                total += len(rows)
            conn.commit()
            log.info("  [%d/%d] %s: %d linhas (acum %d)",
                     i, len(dates), date, len(rows), total)
    log.info("Backfill concluido: %d linhas historicas", total)
    return total
