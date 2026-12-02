# -*- coding: utf-8 -*-
"""
Camada de persistencia (SQLite). Uma unica base local acumula:
  - catalogo de cartas e coleccoes
  - series historicas de preco (raw e graded)
  - snapshots de populacao PSA (opcional)
  - scores de cada rodada semanal (para acompanhar a evolucao do ranking)

Chave primaria de carta = productId do TCGplayer (via tcgcsv), que e o mesmo
sistema de ID do backbone. Enriquecimentos (pokemontcg.io / PPT) mapeiam para
esse ID por (set + numero + nome).
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sets (
    set_id          INTEGER PRIMARY KEY,   -- groupId do TCGplayer
    name            TEXT,
    abbreviation    TEXT,
    release_date    TEXT,                  -- YYYY-MM-DD (publishedOn)
    is_supplemental INTEGER,
    card_count      INTEGER,               -- tamanho do set (nossa contagem)
    updated_at      TEXT
);

CREATE TABLE IF NOT EXISTS cards (
    card_id         INTEGER PRIMARY KEY,   -- productId do TCGplayer
    name            TEXT,
    clean_name      TEXT,
    set_id          INTEGER,
    number          TEXT,
    rarity          TEXT,
    card_type       TEXT,
    artist          TEXT,
    image_url       TEXT,
    url             TEXT,
    first_seen      TEXT,
    last_updated    TEXT,
    FOREIGN KEY (set_id) REFERENCES sets(set_id)
);
CREATE INDEX IF NOT EXISTS idx_cards_set ON cards(set_id);
CREATE INDEX IF NOT EXISTS idx_cards_name ON cards(clean_name);

CREATE TABLE IF NOT EXISTS price_history (
    card_id     INTEGER,
    source      TEXT,          -- 'tcgplayer' | 'cardmarket'
    variant     TEXT,          -- Normal | Holofoil | Reverse Holofoil | ...
    date        TEXT,          -- YYYY-MM-DD
    low         REAL,
    mid         REAL,
    high        REAL,
    market      REAL,
    direct_low  REAL,
    PRIMARY KEY (card_id, source, variant, date)
);
CREATE INDEX IF NOT EXISTS idx_ph_card ON price_history(card_id);
CREATE INDEX IF NOT EXISTS idx_ph_date ON price_history(date);

CREATE TABLE IF NOT EXISTS graded_price_history (
    card_id      INTEGER,
    grader       TEXT,         -- PSA | CGC | BGS | SGC
    grade        REAL,         -- 10, 9, ...
    date         TEXT,
    price        REAL,
    sales_count  REAL,
    avg_price    REAL,
    median_price REAL,
    velocity     REAL,
    PRIMARY KEY (card_id, grader, grade, date)
);
CREATE INDEX IF NOT EXISTS idx_gph_card ON graded_price_history(card_id);

CREATE TABLE IF NOT EXISTS population (
    card_id       INTEGER,
    grader        TEXT,
    grade         REAL,
    pop_count     INTEGER,
    snapshot_date TEXT,
    PRIMARY KEY (card_id, grader, grade, snapshot_date)
);
CREATE INDEX IF NOT EXISTS idx_pop_card ON population(card_id);

CREATE TABLE IF NOT EXISTS scores (
    run_date  TEXT,
    card_id   INTEGER,
    horizon   TEXT,            -- short | medium | long
    score     REAL,
    rank      INTEGER,
    subscores TEXT,            -- JSON com o breakdown de fatores
    PRIMARY KEY (run_date, card_id, horizon)
);
CREATE INDEX IF NOT EXISTS idx_scores_run ON scores(run_date, horizon);

CREATE TABLE IF NOT EXISTS runs (
    run_id    TEXT PRIMARY KEY,
    run_date  TEXT,
    status    TEXT,
    notes     TEXT
);

CREATE TABLE IF NOT EXISTS liga_prices (
    card_id     INTEGER,
    language    TEXT,          -- 'ING' | 'PT-BR' | 'JAP'
    condition   TEXT,          -- 'NM' | 'SP' | ...
    liga_brl    REAL,          -- menor preco encontrado (BRL)
    n_listings  INTEGER,       -- quantas ofertas ING+cond
    url         TEXT,
    snapshot    TEXT,          -- YYYY-MM-DD
    PRIMARY KEY (card_id, language, condition, snapshot)
);
CREATE INDEX IF NOT EXISTS idx_liga_card ON liga_prices(card_id);
"""


@contextmanager
def connect(path: Path | None = None):
    conn = sqlite3.connect(str(path or config.DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(path: Path | None = None) -> None:
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn) -> None:
    """Migracoes leves p/ bancos ja existentes (adiciona colunas novas)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(cards)").fetchall()}
    if "artist" not in cols:
        conn.execute("ALTER TABLE cards ADD COLUMN artist TEXT")


# --------------------------------------------------------------------------- #
# Upserts
# --------------------------------------------------------------------------- #
def upsert_set(conn, s: dict) -> None:
    conn.execute(
        """INSERT INTO sets(set_id,name,abbreviation,release_date,is_supplemental,
                            card_count,updated_at)
           VALUES(:set_id,:name,:abbreviation,:release_date,:is_supplemental,
                  :card_count,:updated_at)
           ON CONFLICT(set_id) DO UPDATE SET
             name=excluded.name, abbreviation=excluded.abbreviation,
             release_date=excluded.release_date,
             is_supplemental=excluded.is_supplemental,
             card_count=excluded.card_count, updated_at=excluded.updated_at""",
        s,
    )


def upsert_card(conn, c: dict) -> None:
    conn.execute(
        """INSERT INTO cards(card_id,name,clean_name,set_id,number,rarity,
                             card_type,image_url,url,first_seen,last_updated)
           VALUES(:card_id,:name,:clean_name,:set_id,:number,:rarity,
                  :card_type,:image_url,:url,:first_seen,:last_updated)
           ON CONFLICT(card_id) DO UPDATE SET
             name=excluded.name, clean_name=excluded.clean_name,
             set_id=excluded.set_id, number=excluded.number,
             rarity=excluded.rarity, card_type=excluded.card_type,
             image_url=excluded.image_url, url=excluded.url,
             last_updated=excluded.last_updated""",
        c,
    )


def insert_prices(conn, rows: list[dict]) -> None:
    conn.executemany(
        """INSERT OR REPLACE INTO price_history
           (card_id,source,variant,date,low,mid,high,market,direct_low)
           VALUES(:card_id,:source,:variant,:date,:low,:mid,:high,:market,
                  :direct_low)""",
        rows,
    )


def insert_graded(conn, rows: list[dict]) -> None:
    conn.executemany(
        """INSERT OR REPLACE INTO graded_price_history
           (card_id,grader,grade,date,price,sales_count,avg_price,
            median_price,velocity)
           VALUES(:card_id,:grader,:grade,:date,:price,:sales_count,
                  :avg_price,:median_price,:velocity)""",
        rows,
    )


def insert_population(conn, rows: list[dict]) -> None:
    conn.executemany(
        """INSERT OR REPLACE INTO population
           (card_id,grader,grade,pop_count,snapshot_date)
           VALUES(:card_id,:grader,:grade,:pop_count,:snapshot_date)""",
        rows,
    )


def clear_scores_for_run(conn, run_date: str) -> None:
    """Remove scores da mesma data antes de regravar (evita residuo em re-runs)."""
    conn.execute("DELETE FROM scores WHERE run_date=?", (run_date,))


def save_scores(conn, rows: list[dict]) -> None:
    conn.executemany(
        """INSERT OR REPLACE INTO scores
           (run_date,card_id,horizon,score,rank,subscores)
           VALUES(:run_date,:card_id,:horizon,:score,:rank,:subscores)""",
        rows,
    )


def record_run(conn, run_id: str, run_date: str, status: str, notes: str = "") -> None:
    conn.execute(
        """INSERT OR REPLACE INTO runs(run_id,run_date,status,notes)
           VALUES(?,?,?,?)""",
        (run_id, run_date, status, notes),
    )


def counts(conn) -> dict:
    out = {}
    for t in ("sets", "cards", "price_history", "graded_price_history",
              "population"):
        out[t] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    return out
