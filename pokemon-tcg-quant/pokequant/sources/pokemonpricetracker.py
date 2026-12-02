# -*- coding: utf-8 -*-
"""
UPGRADE PAGO (~US$9,99/mes): PokemonPriceTracker  ==  ATIVO  ==
https://www.pokemonpricetracker.com  -> plano "API"

Adiciona o que o tier gratis NAO tem:
  - precos GRADED por empresa e nota (PSA/CGC/BGS/SGC), de vendas fechadas do eBay
  - LIQUIDEZ real: contagem de vendas + volume diario (velocidade) por nota
  - tendencia de mercado por nota

NAO inclui populacao PSA (isso e do plano Business US$99).

Formato real da API (verificado ao vivo 2026-07-20):
  - /cards EXIGE um filtro (nao pagina tudo). Aceita tcgPlayerId, setId, set,
    search, rarity, etc. tcgPlayerId == productId do TCGplayer == nosso card_id,
    e setId == nosso groupId -> mapeamento 1:1, sem fuzzy match.
  - Com includeEbay=true, card['ebay']['salesByGrade'] = {
        'psa10': {count, averagePrice, medianPrice, dailyVolume7Day, marketTrend,
                  smartMarketPrice:{price,confidence,...}, ...}, 'psa9': {...}, ...}

Como o credito e limitado (20k/dia, 60 req/min), NAO cobrimos as ~14k cartas:
o main busca graded so para os melhores candidatos (uniao dos top-N por horizonte
da 1a passada gratis) via sync_for_cards().
"""
from __future__ import annotations

import re
import time
import logging
import datetime as dt

from .. import config, db
from ..http import get_json

log = logging.getLogger("pokequant.ppt")


def _headers() -> dict:
    return {"Authorization": f"Bearer {config.PPT_API_KEY}"}


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def probe() -> dict | None:
    """Amostra crua p/ inspecionar o formato (usa filtro obrigatorio)."""
    return get_json(f"{config.PPT_BASE}/cards",
                    params={"search": "Charizard", "includeEbay": "true",
                            "limit": 3},
                    headers=_headers())


def fetch_card(tcgplayer_id: int) -> dict | None:
    """Busca uma carta pelo tcgPlayerId (== nosso card_id) com dados de eBay."""
    data = get_json(
        f"{config.PPT_BASE}/cards",
        params={"tcgPlayerId": str(tcgplayer_id),
                "includeEbay": "true", "includeHistory": "false"},
        headers=_headers(), sleep=config.PPT_REQUEST_SLEEP,
    )
    if not data:
        return None
    items = data.get("data") or data.get("cards") or data.get("results") or []
    if isinstance(items, dict):      # filtro por tcgPlayerId retorna objeto unico
        return items
    return items[0] if items else None


def _extract_graded(card: dict) -> list[dict]:
    """Normaliza card['ebay']['salesByGrade'] em linhas (grader, grade, preco, liquidez)."""
    eb = card.get("ebay") or {}
    sbg = eb.get("salesByGrade") or {}
    out = []
    for key, gv in sbg.items():
        if not isinstance(gv, dict):
            continue
        # chaves: 'psa10', 'psa9', 'cgc8_5' (=8.5), 'bgs9', 'ungraded' (ignorada)
        norm = str(key).replace("_", ".")
        m = re.match(r"([a-zA-Z]+)([0-9]+(?:\.[0-9])?)", norm)
        if not m:
            continue
        grader = m.group(1).upper()          # PSA / BGS / CGC / SGC
        grade = float(m.group(2))            # 10, 9, 8.5, ...
        smart = (gv.get("smartMarketPrice") or {}).get("price")
        price = _f(smart) or _f(gv.get("marketPrice7Day")) \
            or _f(gv.get("medianPrice")) or _f(gv.get("averagePrice"))
        out.append({
            "grader": grader, "grade": grade, "price": price,
            "sales_count": _f(gv.get("count")),
            "avg_price": _f(gv.get("averagePrice")),
            "median_price": _f(gv.get("medianPrice")),
            "velocity": _f(gv.get("dailyVolume7Day")),
        })
    return out


def ensure_artists(card_ids: list[int]) -> int:
    """Busca e cacheia o ARTISTA (via PPT, casa exato por card_id) das cartas
    indicadas que ainda nao tem artista no banco. Idempotente/cacheado."""
    if not config.ENABLE_PPT or not card_ids:
        return 0
    card_ids = [int(x) for x in card_ids]
    with db.connect() as conn:
        have = {r[0] for r in conn.execute(
            f"""SELECT card_id FROM cards WHERE artist IS NOT NULL AND artist<>''
                 AND card_id IN ({','.join('?'*len(card_ids))})""", card_ids)}
    todo = [c for c in card_ids if c not in have]
    if not todo:
        return 0
    log.info("PPT artistas: buscando %d cartas (%d em cache)", len(todo), len(have))
    updates = []
    for i, cid in enumerate(todo, 1):
        card = fetch_card(cid)
        art = (card or {}).get("artist")
        # grava '?' quando o PPT nao tem artista -> nao re-busca em rodadas futuras
        updates.append((str(art).strip() if art else "?", int(cid)))
        if i % 50 == 0:
            log.info("  ... %d/%d artistas", i, len(todo))
    if updates:
        with db.connect() as conn:
            conn.executemany("UPDATE cards SET artist=? WHERE card_id=?", updates)
    log.info("PPT artistas: %d preenchidos", len(updates))
    return len(updates)


def sync_for_cards(card_ids: list[int]) -> int:
    """
    Busca graded/liquidez das cartas indicadas (nossos card_id == tcgPlayerId).
    Respeita 60 req/min. Grava snapshot datado em graded_price_history.
    """
    if not config.ENABLE_PPT:
        log.info("PokemonPriceTracker desligado (defina PPT_API_KEY)")
        return 0
    if not card_ids:
        return 0
    card_ids = card_ids[: config.PPT_MAX_CARDS]
    today = dt.date.today().isoformat()
    graded_rows, matched = [], 0

    for i, cid in enumerate(card_ids, 1):
        card = fetch_card(cid)
        if not card:
            continue
        rows = _extract_graded(card)
        if not rows:
            continue
        matched += 1
        for r in rows:
            r.update({"card_id": int(cid), "date": today})
            graded_rows.append(r)
        if i % 50 == 0:
            log.info("  PPT %d/%d cartas (%d com graded)", i, len(card_ids), matched)

    if graded_rows:
        with db.connect() as conn:
            db.insert_graded(conn, graded_rows)
    log.info("PPT: %d/%d cartas com graded, %d linhas",
             matched, len(card_ids), len(graded_rows))
    return matched
