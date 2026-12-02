"""Persistência do AUM (SQLite).

Carrega o AUM de fechamento (EOD) de um dia como abertura (SOD) do próximo,
e auditoria de todo evento (open_day, close_day, manual_reset).
"""
from __future__ import annotations

import getpass
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "cache" / "account_state.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS aum_history (
    session_date TEXT PRIMARY KEY,
    opening_aum  REAL NOT NULL,
    closing_aum  REAL,
    updated_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aum_audit (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    user      TEXT NOT NULL,
    event     TEXT NOT NULL,
    prev_aum  REAL,
    new_aum   REAL NOT NULL,
    notes     TEXT
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


class AccountStore:
    def __init__(self, db_path: Path | None = None):
        self._path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def load_last_closing_aum(self) -> tuple[date, float] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT session_date, closing_aum FROM aum_history "
                "WHERE closing_aum IS NOT NULL "
                "ORDER BY session_date DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return date.fromisoformat(row[0]), float(row[1])

    def get_or_create_opening_aum(self, session_date: date, *, default_aum: float) -> float:
        """Resolve o AUM de abertura do dia.

        - Se já existe registro hoje → retorna o opening_aum existente (idempotente).
        - Senão, herda do closing_aum do último dia anterior.
        - Sem histórico → usa default_aum (vindo do risk_limits.yaml).
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT opening_aum FROM aum_history WHERE session_date = ?",
                (session_date.isoformat(),),
            ).fetchone()
            if row is not None:
                return float(row[0])

            prev = conn.execute(
                "SELECT closing_aum FROM aum_history "
                "WHERE closing_aum IS NOT NULL AND session_date < ? "
                "ORDER BY session_date DESC LIMIT 1",
                (session_date.isoformat(),),
            ).fetchone()
            opening = float(prev[0]) if prev is not None else float(default_aum)

            now = _now_iso()
            conn.execute(
                "INSERT INTO aum_history (session_date, opening_aum, updated_at) "
                "VALUES (?, ?, ?)",
                (session_date.isoformat(), opening, now),
            )
            conn.execute(
                "INSERT INTO aum_audit (ts, user, event, prev_aum, new_aum, notes) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (now, _user(), "open_day", None, opening, f"session={session_date.isoformat()}"),
            )
            return opening

    def save_closing_aum(self, session_date: date, closing_aum: float) -> None:
        with self._connect() as conn:
            now = _now_iso()
            row = conn.execute(
                "SELECT opening_aum FROM aum_history WHERE session_date = ?",
                (session_date.isoformat(),),
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO aum_history (session_date, opening_aum, closing_aum, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (session_date.isoformat(), closing_aum, closing_aum, now),
                )
                prev_for_audit = None
            else:
                conn.execute(
                    "UPDATE aum_history SET closing_aum = ?, updated_at = ? "
                    "WHERE session_date = ?",
                    (closing_aum, now, session_date.isoformat()),
                )
                prev_for_audit = float(row[0])
            conn.execute(
                "INSERT INTO aum_audit (ts, user, event, prev_aum, new_aum, notes) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (now, _user(), "close_day", prev_for_audit, closing_aum,
                 f"session={session_date.isoformat()}"),
            )

    def manual_reset(
        self,
        new_aum: float,
        *,
        notes: str = "",
        session_date: date | None = None,
    ) -> None:
        """Reset manual do AUM. Permitido em qualquer ambiente.

        Toda chamada é registrada em `aum_audit` (timestamp UTC + usuário do SO);
        a auditoria é o controle de governança, não uma trava por ambiente.
        """
        sd = session_date or date.today()
        with self._connect() as conn:
            prev_row = conn.execute(
                "SELECT closing_aum FROM aum_history "
                "WHERE closing_aum IS NOT NULL "
                "ORDER BY session_date DESC LIMIT 1"
            ).fetchone()
            prev = float(prev_row[0]) if prev_row else None

            now = _now_iso()
            conn.execute("DELETE FROM aum_history WHERE session_date = ?", (sd.isoformat(),))
            conn.execute(
                "INSERT INTO aum_history (session_date, opening_aum, closing_aum, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (sd.isoformat(), float(new_aum), float(new_aum), now),
            )
            conn.execute(
                "INSERT INTO aum_audit (ts, user, event, prev_aum, new_aum, notes) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (now, _user(), "manual_reset", prev, float(new_aum), notes or None),
            )

    def audit_trail(self, limit: int = 50) -> list[tuple]:
        with self._connect() as conn:
            return list(
                conn.execute(
                    "SELECT ts, user, event, prev_aum, new_aum, notes "
                    "FROM aum_audit ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            )
