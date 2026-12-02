"""Cache local da composição de índices (DuckDB).

Mesma DB do `IntradayCache` por default — schema independente. PK
`(index_ticker, asof_date, member_ticker)` evita duplicação ao re-fetchar.
`replace_for_date` apaga o snapshot antigo da data antes de inserir o novo,
para que membros que saíram do índice não fiquem "fantasmas" no cache.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from data.reference.types import IndexMember

DEFAULT_DB_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "cache" / "intraday.duckdb"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS index_membership (
    index_ticker  VARCHAR     NOT NULL,
    asof_date     DATE        NOT NULL,
    member_ticker VARCHAR     NOT NULL,
    weight_pct    DOUBLE      NOT NULL,
    fetched_at    TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (index_ticker, asof_date, member_ticker)
);
CREATE INDEX IF NOT EXISTS idx_membership_idx_date
    ON index_membership(index_ticker, asof_date);
"""


class IndexMembershipCache:
    def __init__(self, db_path: Path | None = None) -> None:
        self._path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(self._path)) as conn:
            conn.execute(_SCHEMA)

    def is_cached(self, index_ticker: str, asof_date: date) -> bool:
        with duckdb.connect(str(self._path)) as conn:
            row = conn.execute(
                "SELECT count(*) FROM index_membership "
                "WHERE index_ticker = ? AND asof_date = ?",
                (index_ticker, asof_date),
            ).fetchone()
        return bool(row and row[0] > 0)

    def get_members(
        self, index_ticker: str, asof_date: date
    ) -> list[IndexMember] | None:
        with duckdb.connect(str(self._path)) as conn:
            rows = conn.execute(
                """
                SELECT member_ticker, weight_pct FROM index_membership
                WHERE index_ticker = ? AND asof_date = ?
                ORDER BY weight_pct DESC, member_ticker
                """,
                (index_ticker, asof_date),
            ).fetchall()
        if not rows:
            return None
        return [IndexMember(ticker=r[0], weight_pct=float(r[1])) for r in rows]

    def replace_for_date(
        self,
        index_ticker: str,
        asof_date: date,
        members: list[IndexMember],
    ) -> None:
        """Apaga snapshot antigo e insere o novo. Atomic dentro da connection."""
        now = datetime.now(timezone.utc)
        with duckdb.connect(str(self._path)) as conn:
            conn.execute("BEGIN")
            try:
                conn.execute(
                    "DELETE FROM index_membership "
                    "WHERE index_ticker = ? AND asof_date = ?",
                    (index_ticker, asof_date),
                )
                if members:
                    conn.executemany(
                        "INSERT INTO index_membership VALUES (?, ?, ?, ?, ?)",
                        [
                            (index_ticker, asof_date, m.ticker, m.weight_pct, now)
                            for m in members
                        ],
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
