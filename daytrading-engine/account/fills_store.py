"""Persistência de fills (SQLite). Mesmo DB do `AccountStore` (account_state.db)
— centraliza estado da conta + fills + auditoria.

Cada fill ganha um `id` autoincrement no banco; o `order_id` (PAPER-NNN ou
UUID em LIVE futuro) NÃO é PK — entre runs ele pode reiniciar a sequência
no PaperExecutor, e queremos preservar histórico.

Em paper-trading live, registrar fills é informativo (análise posterior).
Em backtest, a `BacktestResult` já carrega os fills em memória — não passa
por aqui.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from execution.base import Fill, OrderSide

DEFAULT_DB_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "cache" / "account_state.db"
)

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS fills (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     TEXT    NOT NULL,
    ticker       TEXT    NOT NULL,
    side         TEXT    NOT NULL,
    quantity     INTEGER NOT NULL,
    price        REAL    NOT NULL,
    fees         REAL    NOT NULL DEFAULT 0,
    timestamp    TEXT    NOT NULL,
    strategy_id  TEXT,
    paper_run_id TEXT
);
"""

_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_fills_ticker_ts ON fills(ticker, timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_fills_strategy  ON fills(strategy_id, timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_fills_run       ON fills(paper_run_id, timestamp)",
]


def _migrate(conn: sqlite3.Connection) -> None:
    """Migrações idempotentes para bancos pré-existentes."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(fills)").fetchall()}
    if "paper_run_id" not in cols:
        conn.execute("ALTER TABLE fills ADD COLUMN paper_run_id TEXT")


class FillsStore:
    def __init__(
        self,
        db_path: Path | None = None,
        *,
        paper_run_id: str | None = None,
    ) -> None:
        """`paper_run_id`: UUID do run atual; será gravado em todo fill
        registrado por esta instância. Sem isso, fills ficam sem run_id
        (legado) e o extractor não consegue agrupar."""
        self._path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._run_id = paper_run_id
        with self._connect() as conn:
            # Ordem: cria tabela (com schema novo se nova) → migra colunas
            # em DBs antigos → cria índices (que dependem das colunas).
            conn.execute(_CREATE_TABLE)
            _migrate(conn)
            for idx in _INDEXES:
                conn.execute(idx)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def record(self, fill: Fill) -> None:
        run_id = fill.paper_run_id or self._run_id
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO fills "
                "(order_id, ticker, side, quantity, price, fees, timestamp, "
                " strategy_id, paper_run_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    fill.order_id,
                    fill.ticker,
                    fill.side.value,
                    int(fill.quantity),
                    float(fill.price),
                    float(fill.fees),
                    fill.timestamp.isoformat(),
                    fill.strategy_id,
                    run_id,
                ),
            )

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT count(*) FROM fills").fetchone()
        return int(row[0])

    def query(
        self,
        ticker: str | None = None,
        strategy_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int | None = None,
    ) -> list[Fill]:
        sql = ("SELECT order_id, ticker, side, quantity, price, fees, "
               "timestamp, strategy_id, paper_run_id FROM fills WHERE 1=1")
        params: list = []
        if ticker is not None:
            sql += " AND ticker = ?"
            params.append(ticker)
        if strategy_id is not None:
            sql += " AND strategy_id = ?"
            params.append(strategy_id)
        if since is not None:
            sql += " AND timestamp >= ?"
            params.append(since.isoformat())
        if until is not None:
            sql += " AND timestamp < ?"
            params.append(until.isoformat())
        sql += " ORDER BY timestamp"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        return [
            Fill(
                order_id=r[0], ticker=r[1], side=OrderSide(r[2]),
                quantity=int(r[3]), price=float(r[4]),
                timestamp=datetime.fromisoformat(r[6]),
                fees=float(r[5]), strategy_id=r[7],
                paper_run_id=r[8],
            )
            for r in rows
        ]
