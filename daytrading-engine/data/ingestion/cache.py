"""Cache local de barras intradiárias em DuckDB.

Refetch só acontece para ranges que faltam — uma vez bichado em cache,
não consome quota Bloomberg de novo.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from data.ingestion.types import Bar

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "cache" / "intraday.duckdb"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS intraday_bars (
    ticker            VARCHAR  NOT NULL,
    ts_open           TIMESTAMPTZ NOT NULL,
    ts_close          TIMESTAMPTZ NOT NULL,
    open              DOUBLE   NOT NULL,
    high              DOUBLE   NOT NULL,
    low               DOUBLE   NOT NULL,
    close             DOUBLE   NOT NULL,
    volume            BIGINT   NOT NULL,
    num_events        BIGINT   NOT NULL DEFAULT 0,
    interval_minutes  INTEGER  NOT NULL,
    PRIMARY KEY (ticker, ts_open, interval_minutes)
);
CREATE INDEX IF NOT EXISTS idx_bars_ticker_ts
    ON intraday_bars(ticker, ts_open);

-- Ledger: registra quais (ticker, dia, intervalo) já foram consultados via
-- IntradayBarRequest. Evita refetch de dias sem barras (feriado, fim de
-- semana) — sem isso, o loader pediria de novo e gastaria quota.
CREATE TABLE IF NOT EXISTS cache_meta (
    ticker            VARCHAR  NOT NULL,
    session_date      DATE     NOT NULL,
    interval_minutes  INTEGER  NOT NULL,
    fetched_at        TIMESTAMPTZ NOT NULL,
    bar_count         INTEGER  NOT NULL,
    PRIMARY KEY (ticker, session_date, interval_minutes)
);
"""


def _to_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class IntradayCache:
    def __init__(self, db_path: Path | None = None) -> None:
        self._path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(self._path)) as conn:
            conn.execute(_SCHEMA)

    def insert_bars(self, bars: list[Bar], interval_minutes: int) -> int:
        if not bars:
            return 0
        rows = [
            (
                b.ticker,
                _to_utc(b.ts_open),
                _to_utc(b.ts_close),
                b.open, b.high, b.low, b.close,
                b.volume, b.num_events,
                int(interval_minutes),
            )
            for b in bars
        ]
        with duckdb.connect(str(self._path)) as conn:
            before = conn.execute("SELECT count(*) FROM intraday_bars").fetchone()[0]
            conn.executemany(
                "INSERT OR IGNORE INTO intraday_bars VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            after = conn.execute("SELECT count(*) FROM intraday_bars").fetchone()[0]
        return int(after - before)

    def get_bars(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        interval_minutes: int = 1,
    ) -> list[Bar]:
        with duckdb.connect(str(self._path)) as conn:
            rows = conn.execute(
                """
                SELECT ticker, ts_open, ts_close, open, high, low, close,
                       volume, num_events
                FROM intraday_bars
                WHERE ticker = ?
                  AND interval_minutes = ?
                  AND ts_open >= ?
                  AND ts_open <  ?
                ORDER BY ts_open
                """,
                (ticker, int(interval_minutes), _to_utc(start), _to_utc(end)),
            ).fetchall()
        return [
            Bar(
                ticker=r[0],
                ts_open=_to_utc(r[1]),
                ts_close=_to_utc(r[2]),
                open=float(r[3]), high=float(r[4]),
                low=float(r[5]),  close=float(r[6]),
                volume=int(r[7]), num_events=int(r[8]),
            )
            for r in rows
        ]

    def coverage(
        self,
        ticker: str,
        interval_minutes: int = 1,
    ) -> tuple[datetime, datetime] | None:
        with duckdb.connect(str(self._path)) as conn:
            row = conn.execute(
                """
                SELECT MIN(ts_open), MAX(ts_open) FROM intraday_bars
                WHERE ticker = ? AND interval_minutes = ?
                """,
                (ticker, int(interval_minutes)),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return _to_utc(row[0]), _to_utc(row[1])

    def tickers(self) -> list[str]:
        with duckdb.connect(str(self._path)) as conn:
            rows = conn.execute(
                "SELECT DISTINCT ticker FROM intraday_bars ORDER BY ticker"
            ).fetchall()
        return [r[0] for r in rows]

    # ---------- ledger (cache_meta) ----------
    def mark_fetched(
        self,
        ticker: str,
        session_date: date,
        interval_minutes: int,
        bar_count: int,
    ) -> None:
        with duckdb.connect(str(self._path)) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cache_meta
                (ticker, session_date, interval_minutes, fetched_at, bar_count)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    ticker,
                    session_date,
                    int(interval_minutes),
                    datetime.now(timezone.utc),
                    int(bar_count),
                ),
            )

    def fetched_dates(
        self,
        ticker: str,
        interval_minutes: int,
        start_date: date,
        end_date: date,
    ) -> set[date]:
        with duckdb.connect(str(self._path)) as conn:
            rows = conn.execute(
                """
                SELECT session_date FROM cache_meta
                WHERE ticker = ? AND interval_minutes = ?
                  AND session_date >= ? AND session_date <= ?
                """,
                (ticker, int(interval_minutes), start_date, end_date),
            ).fetchall()
        return {r[0] for r in rows}
