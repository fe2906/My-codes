# -*- coding: utf-8 -*-
"""
ENRIQUECIMENTO GRATIS (opcional): pokemontcg.io (api.pokemontcg.io/v2)

Adiciona precos do Cardmarket (mercado europeu, EUR) como sinal auxiliar e uma
raridade canonica. NAO e a fonte primaria - o backbone e o tcgcsv. O casamento
entre o catalogo pokemontcg.io e o productId do TCGplayer e feito por
(nome-limpo-do-set + numero da carta), que e melhor-esforco e pode nao casar
tudo; por isso o modulo e estritamente opcional e nunca derruba a rodada.

Ligue com:  PQ_ENABLE_POKEMONTCG_IO=1  (e, opcional, POKEMONTCG_API_KEY p/ 20k/dia)
"""
from __future__ import annotations

import re
import logging
import datetime as dt

from .. import config, db
from ..http import get_json

log = logging.getLogger("pokequant.pokemontcg")


def _clean(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _headers() -> dict:
    h = {}
    if config.POKEMONTCG_API_KEY:
        h["X-Api-Key"] = config.POKEMONTCG_API_KEY
    return h


def _iter_all_cards():
    """Paginacao completa de /cards (pageSize maximo = 250)."""
    page, page_size = 1, 250
    while True:
        data = get_json(
            f"{config.POKEMONTCG_BASE}/cards",
            params={"page": page, "pageSize": page_size,
                    "select": "id,name,number,rarity,set,cardmarket"},
            headers=_headers(),
        )
        if not data or not data.get("data"):
            break
        for c in data["data"]:
            yield c
        if len(data["data"]) < page_size:
            break
        page += 1


def enrich() -> int:
    """Casa cartas pokemontcg.io -> nossos card_id e grava preco Cardmarket."""
    if not config.ENABLE_POKEMONTCG_IO:
        log.info("pokemontcg.io desligado (PQ_ENABLE_POKEMONTCG_IO)")
        return 0
    today = dt.date.today().isoformat()

    # Indice (set-limpo, numero) -> card_id, a partir do nosso catalogo tcgcsv.
    with db.connect() as conn:
        idx = {}
        for r in conn.execute(
            """SELECT c.card_id, c.number, s.name AS set_name
                 FROM cards c JOIN sets s ON s.set_id=c.set_id"""):
            if r["number"]:
                num = re.sub(r"^0+", "", str(r["number"]).split("/")[0].strip())
                idx[(_clean(r["set_name"]), num)] = r["card_id"]

    rows, matched = [], 0
    for c in _iter_all_cards():
        cm = (c.get("cardmarket") or {}).get("prices") or {}
        if not cm:
            continue
        setname = _clean((c.get("set") or {}).get("name"))
        num = re.sub(r"^0+", "", str(c.get("number") or "").split("/")[0].strip())
        cid = idx.get((setname, num))
        if not cid:
            continue
        matched += 1
        rows.append({
            "card_id": cid, "source": "cardmarket", "variant": "Normal",
            "date": today,
            "low": cm.get("lowPrice"), "mid": cm.get("averageSellPrice"),
            "high": None, "market": cm.get("trendPrice"),
            "direct_low": cm.get("avg7"),
        })
    if rows:
        with db.connect() as conn:
            db.insert_prices(conn, rows)
    log.info("pokemontcg.io: %d cartas casadas (Cardmarket)", matched)
    return matched


# --------------------------------------------------------------------------- #
def _num(s) -> str:
    """Numero de colecao normalizado: parte antes de '/', sem zeros a esquerda."""
    n = str(s or "").split("/")[0].strip()
    return re.sub(r"^0+", "", n).lower()


def _namekey(name) -> str:
    """Chave do nome sem numeros: 'Tropius 195 193' e 'Tropius - 195/193' -> 'tropius'
    (o cleanName do tcgcsv as vezes traz o numero embutido)."""
    s = re.split(r"\s+-\s+", str(name or "").lower())[0]   # tira ' - 244/198'
    s = re.sub(r"\b\d+\b", " ", s)                          # tira numeros soltos
    return re.sub(r"[^a-z0-9]", "", s)


def _fetch_irsir():
    """Busca todas as IR + SIR do pokemontcg.io (resiliente: pula pagina que falhar)."""
    out = []
    for rar in ("Illustration Rare", "Special Illustration Rare"):
        first = get_json(
            f"{config.POKEMONTCG_BASE}/cards",
            params={"q": f'rarity:"{rar}"', "page": 1, "pageSize": 100,
                    "select": "name,number,artist,set"}, headers=_headers())
        if not first:
            continue
        out.extend(first.get("data") or [])
        total = first.get("totalCount") or 0
        pages = (total + 99) // 100
        for pg in range(2, pages + 1):
            d = get_json(
                f"{config.POKEMONTCG_BASE}/cards",
                params={"q": f'rarity:"{rar}"', "page": pg, "pageSize": 100,
                        "select": "name,number,artist,set"}, headers=_headers())
            if d and d.get("data"):
                out.extend(d["data"])
    return out


def fill_irsir_artists() -> int:
    """Preenche o artista das IR/SIR que ainda nao tem (via pokemontcg.io, gratis).
    Casa por (nome-limpo + numero). Fonte secundaria p/ o que o PPT nao cobre."""
    with db.connect() as conn:
        missing = conn.execute(
            """SELECT card_id, clean_name, name, number FROM cards
               WHERE LOWER(rarity) IN ('illustration rare','special illustration rare')
                 AND (artist IS NULL OR artist='' OR artist='?')""").fetchall()
    if not missing:
        return 0
    src = _fetch_irsir()
    idx = {}
    for c in src:
        art = c.get("artist")
        if not art:
            continue
        idx[(_namekey(c.get("name")), _num(c.get("number")))] = str(art).strip()
    log.info("pokemontcg.io: %d IR/SIR na fonte, %d nossas sem artista",
             len(src), len(missing))
    updates, checked = [], []
    for r in missing:
        nm = _namekey(r["clean_name"] or r["name"])
        art = idx.get((nm, _num(r["number"])))
        if art:
            updates.append((art, r["card_id"]))
        else:
            checked.append((int(r["card_id"]),))   # verificado nas 2 fontes, sem match
    with db.connect() as conn:
        if updates:
            conn.executemany("UPDATE cards SET artist=? WHERE card_id=?", updates)
        # marca 'n/a' os nao-encontrados -> nao re-busca toda semana (so >=1 fonte OK)
        if src and checked:
            conn.executemany("UPDATE cards SET artist='n/a' WHERE card_id=?", checked)
    log.info("pokemontcg.io: %d artistas preenchidos, %d marcados n/a",
             len(updates), len(checked) if src else 0)
    return len(updates)
