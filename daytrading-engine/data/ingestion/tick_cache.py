"""Cache local de ticks intradiários (DuckDB) — mesma DB que `intraday_bars`.

PK natural `(ticker, ts, tick_type, price, size)` faz refetch idempotente
sem complicação. Risco: dois trades genuinamente idênticos no mesmo
microssegundo seriam dedupados como um — aceito (raríssimo em B3/Nasdaq;
e impacto numa estratégia VPIN é mínimo).

Usado por backtest de microestrutura (VPIN). Para OBI/book reconstrução,
precisaria de bid/ask pareados em mesma janela — nesta rodada cacheamos
TRADE only; BID/ASK isolados ficam para uma rodada futura se preciso.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import duckdb

from data.ingestion.types import Tick, TickType

DEFAULT_DB_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "cache" / "intraday.duckdb"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS intraday_ticks (
    ticker     VARCHAR     NOT NULL,
    ts         TIMESTAMPTZ NOT NULL,
    tick_type  VARCHAR     NOT NULL,
    price      DOUBLE      NOT NULL,
    size       BIGINT      NOT NULL,
    PRIMARY KEY (ticker, ts, tick_type, price, size)
);
CREATE INDEX IF NOT EXISTS idx_ticks_ticker_ts
    ON intraday_ticks(ticker, ts);

-- Ledger paralelo ao cache_meta dos bars: registra dias já consultados
-- para que feriado/zero-volume não cause refetch.
CREATE TABLE IF NOT EXISTS tick_cache_meta (
    ticker        VARCHAR     NOT NULL,
    session_date  DATE        NOT NULL,
    fetched_at    TIMESTAMPTZ NOT NULL,
    tick_count    INTEGER     NOT NULL,
    PRIMARY KEY (ticker, session_date)
);
"""


def _to_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class IntradayTickCache:
    def __init__(self, db_path: Path | None = None) -> None:
        self._path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(self._path)) as conn:
            conn.execute(_SCHEMA)

    def insert_ticks(self, ticks: list[Tick]) -> int:
        if not ticks:
            return 0
        rows = [
            (t.ticker, _to_utc(t.ts), t.tick_type.value, float(t.price), int(t.size))
            for t in ticks
        ]
        with duckdb.connect(str(self._path)) as conn:
            before = conn.execute("SELECT count(*) FROM intraday_ticks").fetchone()[0]
            conn.executemany(
                "INSERT OR IGNORE INTO intraday_ticks VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            after = conn.execute("SELECT count(*) FROM intraday_ticks").fetchone()[0]
        return int(after - before)

    def get_ticks(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        tick_types: list[TickType] | None = None,
    ) -> list[Tick]:
        sql = (
            "SELECT ticker, ts, tick_type, price, size FROM intraday_ticks "
            "WHERE ticker = ? AND ts >= ? AND ts < ?"
        )
        params: list = [ticker, _to_utc(start), _to_utc(end)]
        if tick_types is not None:
            placeholders = ",".join("?" * len(tick_types))
            sql += f" AND tick_type IN ({placeholders})"
            params.extend([t.value for t in tick_types])
        sql += " ORDER BY ts"

        with duckdb.connect(str(self._path)) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            Tick(
                ticker=r[0], ts=_to_utc(r[1]),
                tick_type=TickType(r[2]),
                price=float(r[3]), size=int(r[4]),
            )
            for r in rows
        ]

    def coverage(self, ticker: str) -> tuple[datetime, datetime] | None:
        with duckdb.connect(str(self._path)) as conn:
            row = conn.execute(
                "SELECT MIN(ts), MAX(ts) FROM intraday_ticks WHERE ticker = ?",
                (ticker,),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return _to_utc(row[0]), _to_utc(row[1])

    def mark_fetched(self, ticker: str, session_date: date, tick_count: int) -> None:
        with duckdb.connect(str(self._path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO tick_cache_meta "
                "(ticker, session_date, fetched_at, tick_count) "
                "VALUES (?, ?, ?, ?)",
                (ticker, session_date, datetime.now(timezone.utc), int(tick_count)),
            )

    def fetched_dates(
        self, ticker: str, start_date: date, end_date: date,
    ) -> set[date]:
        with duckdb.connect(str(self._path)) as conn:
            rows = conn.execute(
                "SELECT session_date FROM tick_cache_meta "
                "WHERE ticker = ? AND session_date >= ? AND session_date <= ?",
                (ticker, start_date, end_date),
            ).fetchall()
        return {r[0] for r in rows}
