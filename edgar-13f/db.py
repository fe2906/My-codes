"""SQLite storage for 13F holdings, filings, and change log."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS managers (
    cik          TEXT PRIMARY KEY,
    slug         TEXT UNIQUE NOT NULL,
    name         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS filings (
    accession_number   TEXT PRIMARY KEY,
    cik                TEXT NOT NULL,
    form_type          TEXT NOT NULL,
    filed_date         TEXT NOT NULL,        -- YYYY-MM-DD (data de submissão)
    period_of_report   TEXT NOT NULL,        -- YYYY-MM-DD (fim do trimestre reportado)
    total_value_usd    REAL,                 -- soma do value (normalizado p/ USD)
    holdings_count     INTEGER,
    is_amendment       INTEGER NOT NULL DEFAULT 0,
    fetched_at         TEXT NOT NULL,
    FOREIGN KEY (cik) REFERENCES managers(cik)
);
CREATE INDEX IF NOT EXISTS idx_filings_cik_period
    ON filings(cik, period_of_report DESC);

CREATE TABLE IF NOT EXISTS holdings (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    accession_number    TEXT NOT NULL,
    cusip               TEXT NOT NULL,
    issuer_name         TEXT NOT NULL,
    class_title         TEXT,
    value_usd           REAL NOT NULL,       -- valor de mercado em USD
    shares              INTEGER NOT NULL,
    sh_prn              TEXT,                -- SH ou PRN
    put_call            TEXT,                -- PUT, CALL, ou NULL
    investment_discretion TEXT,
    FOREIGN KEY (accession_number) REFERENCES filings(accession_number)
);
CREATE INDEX IF NOT EXISTS idx_holdings_acc ON holdings(accession_number);
CREATE INDEX IF NOT EXISTS idx_holdings_cusip ON holdings(cusip);

CREATE TABLE IF NOT EXISTS changes (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    cik                 TEXT NOT NULL,
    current_filing      TEXT NOT NULL,
    previous_filing     TEXT,
    period_current      TEXT NOT NULL,
    period_previous     TEXT,
    cusip               TEXT NOT NULL,
    issuer_name         TEXT NOT NULL,
    change_type         TEXT NOT NULL,       -- NEW, EXITED, INCREASED, REDUCED, UNCHANGED
    prev_shares         INTEGER,
    curr_shares         INTEGER,
    delta_shares        INTEGER,
    delta_pct           REAL,
    prev_value_usd      REAL,
    curr_value_usd      REAL,
    delta_value_usd     REAL,
    detected_at         TEXT NOT NULL,
    FOREIGN KEY (cik) REFERENCES managers(cik)
);
CREATE INDEX IF NOT EXISTS idx_changes_cik_detected
    ON changes(cik, detected_at DESC);

CREATE TABLE IF NOT EXISTS run_log (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at          TEXT NOT NULL,
    finished_at         TEXT,
    managers_requested  TEXT,                -- lista de slugs separada por vírgula, ou ALL
    managers_checked    INTEGER NOT NULL DEFAULT 0,
    new_filings         INTEGER NOT NULL DEFAULT 0,
    notes               TEXT
);

CREATE TABLE IF NOT EXISTS instruments (
    cusip               TEXT PRIMARY KEY,
    ticker              TEXT,                -- ex: AAPL
    bbg_ticker          TEXT,                -- ex: "AAPL US Equity"
    composite_figi      TEXT,                -- ex: BBG000B9XRY4
    security_name       TEXT,
    exch_code           TEXT,
    security_type       TEXT,
    resolved_at         TEXT NOT NULL,
    source              TEXT                  -- 'openfigi', 'manual', etc.
);
CREATE INDEX IF NOT EXISTS idx_instruments_ticker ON instruments(ticker);

-- Schedule 13D / 13G (compras ≥5% reportadas pela gestora)
CREATE TABLE IF NOT EXISTS ownership_filings (
    accession_number    TEXT PRIMARY KEY,
    filer_cik           TEXT NOT NULL,        -- gestora (referência managers.cik se cadastrada)
    filer_name          TEXT NOT NULL,
    issuer_name         TEXT,
    issuer_cik          TEXT,
    cusip               TEXT,
    class_title         TEXT,
    form_type           TEXT NOT NULL,        -- SC 13D, SC 13G, SC 13D/A, SC 13G/A
    filed_date          TEXT NOT NULL,
    event_date          TEXT,
    shares_owned        INTEGER,
    percent_class       REAL,
    sole_voting         INTEGER,
    shared_voting       INTEGER,
    is_amendment        INTEGER NOT NULL DEFAULT 0,
    fetched_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ownership_filer ON ownership_filings(filer_cik, filed_date DESC);
CREATE INDEX IF NOT EXISTS idx_ownership_issuer ON ownership_filings(issuer_cik);
CREATE INDEX IF NOT EXISTS idx_ownership_cusip ON ownership_filings(cusip);

-- Form 4 (insider transactions)
CREATE TABLE IF NOT EXISTS insider_transactions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    accession_number    TEXT NOT NULL,
    txn_idx             INTEGER NOT NULL,    -- ordem dentro do filing
    is_derivative       INTEGER NOT NULL DEFAULT 0,
    issuer_cik          TEXT NOT NULL,
    issuer_name         TEXT NOT NULL,
    issuer_ticker       TEXT,
    reporter_cik        TEXT,
    reporter_name       TEXT NOT NULL,
    reporter_relationship TEXT,               -- "Director", "Officer: CEO", etc.
    transaction_date    TEXT NOT NULL,
    transaction_code    TEXT NOT NULL,        -- P, S, M, A, etc.
    security_title      TEXT,                  -- ex: "Common Stock"
    shares              REAL,
    price_per_share     REAL,
    total_value_usd     REAL,                  -- shares × price
    shares_after        REAL,                  -- holdings remanescentes
    direct_ownership    INTEGER NOT NULL DEFAULT 1,
    filed_date          TEXT NOT NULL,
    fetched_at          TEXT NOT NULL,
    UNIQUE (accession_number, txn_idx, is_derivative)
);
CREATE INDEX IF NOT EXISTS idx_insider_issuer ON insider_transactions(issuer_cik, transaction_date DESC);
CREATE INDEX IF NOT EXISTS idx_insider_code ON insider_transactions(transaction_code);
CREATE INDEX IF NOT EXISTS idx_insider_filed ON insider_transactions(filed_date DESC);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")  # 30s pra retentar locks
    return conn


def init_db(db_path: str | Path) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)


@contextmanager
def transaction(conn: sqlite3.Connection):
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def upsert_manager(conn: sqlite3.Connection, cik: str, slug: str, name: str) -> None:
    """Insere gestora. Se slug já existe (CIK pode ter sido auto-fixed), só
    atualiza nome — preserva CIK existente. Se slug é novo mas CIK conflita,
    é ignorado (já cadastrada com outro slug)."""
    existing = conn.execute(
        "SELECT cik FROM managers WHERE slug = ? OR cik = ?", (slug, cik)
    ).fetchone()
    if existing is None:
        conn.execute(
            "INSERT INTO managers(cik, slug, name) VALUES (?, ?, ?)",
            (cik, slug, name),
        )
    else:
        # Atualiza nome (não muda CIK preservando auto-fixes)
        conn.execute(
            "UPDATE managers SET name = ? WHERE slug = ?", (name, slug),
        )


def known_accessions(conn: sqlite3.Connection, cik: str) -> set[str]:
    rows = conn.execute(
        "SELECT accession_number FROM filings WHERE cik = ?", (cik,)
    ).fetchall()
    return {r["accession_number"] for r in rows}


def latest_filing_before(
    conn: sqlite3.Connection, cik: str, period: str
) -> sqlite3.Row | None:
    """Filing mais recente do mesmo CIK com period_of_report < `period`."""
    return conn.execute(
        """SELECT * FROM filings
           WHERE cik = ? AND period_of_report < ? AND is_amendment = 0
           ORDER BY period_of_report DESC LIMIT 1""",
        (cik, period),
    ).fetchone()


def holdings_for(
    conn: sqlite3.Connection, accession_number: str
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM holdings WHERE accession_number = ?", (accession_number,)
    ).fetchall()


def list_managers(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM managers ORDER BY name").fetchall()


def manager_by_slug(conn: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM managers WHERE slug = ?", (slug,)).fetchone()


def changes_since(
    conn: sqlite3.Connection, detected_at_iso: str
) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT c.*, m.name AS manager_name, m.slug AS manager_slug
           FROM changes c JOIN managers m ON m.cik = c.cik
           WHERE c.detected_at >= ?
           ORDER BY m.name, ABS(COALESCE(c.delta_value_usd, 0)) DESC""",
        (detected_at_iso,),
    ).fetchall()
