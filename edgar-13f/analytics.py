"""Agregações cross-manager e por gestora a partir do DB.

NET% aqui = % sobre o `total_value_usd` do filing da gestora (soma de todas as
posições 13F daquela gestora). NÃO é AUM real (vide README).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass
class PortfolioRow:
    cusip: str
    issuer_name: str
    class_title: str | None
    put_call: str | None
    value_usd: float
    shares: int
    pct_portfolio: float            # % do portfólio 13F
    prev_value_usd: float | None
    delta_value_usd: float | None
    delta_pct: float | None         # variação % de shares q-o-q
    change_type: str | None         # NEW/EXITED/INCREASED/REDUCED/UNCHANGED


def latest_filing(conn: sqlite3.Connection, cik: str) -> sqlite3.Row | None:
    """Filing mais recente NÃO-amendment do CIK."""
    return conn.execute(
        """SELECT * FROM filings WHERE cik = ? AND is_amendment = 0
           ORDER BY period_of_report DESC LIMIT 1""",
        (cik,),
    ).fetchone()


def portfolio_snapshot(
    conn: sqlite3.Connection, cik: str, top_n: int | None = None
) -> tuple[sqlite3.Row | None, list[PortfolioRow]]:
    """Retorna o último filing + holdings com % portfolio e delta vs anterior.

    Se `top_n` for None, retorna todas as posições; senão, top N por value.
    """
    filing = latest_filing(conn, cik)
    if filing is None:
        return None, []

    total = filing["total_value_usd"] or 0.0
    holdings = conn.execute(
        "SELECT * FROM holdings WHERE accession_number = ? ORDER BY value_usd DESC",
        (filing["accession_number"],),
    ).fetchall()

    # busca changes desta filing (computadas no `run`) para enriquecer delta
    changes_rows = conn.execute(
        "SELECT * FROM changes WHERE current_filing = ?",
        (filing["accession_number"],),
    ).fetchall()
    changes_idx = {
        (c["cusip"], "", ""): c for c in changes_rows
    }
    # simplificação: na agregação local nós já consolidamos por (cusip, class, put_call),
    # mas no DB cada change é por CUSIP. Usamos a chave (cusip,) abaixo.

    rows: list[PortfolioRow] = []
    for h in holdings:
        pct = (h["value_usd"] / total * 100.0) if total else 0.0
        ch = next(
            (c for c in changes_rows if c["cusip"] == h["cusip"]),
            None,
        )
        rows.append(PortfolioRow(
            cusip=h["cusip"],
            issuer_name=h["issuer_name"],
            class_title=h["class_title"],
            put_call=h["put_call"],
            value_usd=h["value_usd"],
            shares=h["shares"],
            pct_portfolio=pct,
            prev_value_usd=ch["prev_value_usd"] if ch else None,
            delta_value_usd=ch["delta_value_usd"] if ch else None,
            delta_pct=ch["delta_pct"] if ch else None,
            change_type=ch["change_type"] if ch else None,
        ))

    if top_n is not None:
        rows = rows[:top_n]
    return filing, rows


@dataclass
class CrossManagerExposure:
    cik: str
    manager_name: str
    manager_slug: str
    filing_period: str
    value_usd: float
    shares: int
    pct_portfolio: float
    put_call: str | None
    delta_value_usd: float | None
    delta_pct: float | None
    change_type: str | None


def cross_manager_exposure(
    conn: sqlite3.Connection, cusip: str
) -> list[CrossManagerExposure]:
    """Para um CUSIP, lista todas as gestoras que têm posição nele no filing
    mais recente, ordenado por % portfólio desc.
    """
    rows = conn.execute(
        """
        WITH last_filings AS (
            SELECT f.* FROM filings f
            JOIN (
                SELECT cik, MAX(period_of_report) AS max_period
                FROM filings WHERE is_amendment = 0 GROUP BY cik
            ) m ON m.cik = f.cik AND m.max_period = f.period_of_report
            WHERE f.is_amendment = 0
        )
        SELECT m.cik, m.name AS manager_name, m.slug AS manager_slug,
               lf.period_of_report AS filing_period,
               lf.total_value_usd AS total_portfolio,
               h.value_usd, h.shares, h.put_call,
               c.delta_value_usd, c.delta_pct, c.change_type
        FROM managers m
        JOIN last_filings lf ON lf.cik = m.cik
        JOIN holdings h ON h.accession_number = lf.accession_number
        LEFT JOIN changes c ON c.current_filing = lf.accession_number
                            AND c.cusip = h.cusip
        WHERE h.cusip = ?
        ORDER BY (h.value_usd / NULLIF(lf.total_value_usd, 0)) DESC
        """,
        (cusip,),
    ).fetchall()

    out: list[CrossManagerExposure] = []
    for r in rows:
        total = r["total_portfolio"] or 0.0
        pct = (r["value_usd"] / total * 100.0) if total else 0.0
        out.append(CrossManagerExposure(
            cik=r["cik"],
            manager_name=r["manager_name"],
            manager_slug=r["manager_slug"],
            filing_period=r["filing_period"],
            value_usd=r["value_usd"],
            shares=r["shares"],
            pct_portfolio=pct,
            put_call=r["put_call"],
            delta_value_usd=r["delta_value_usd"],
            delta_pct=r["delta_pct"],
            change_type=r["change_type"],
        ))
    return out


def search_issuers(conn: sqlite3.Connection, query: str) -> list[sqlite3.Row]:
    """Procura issuer_name nos holdings (substring case-insensitive).

    Retorna DISTINCT (cusip, issuer_name) ordenado por contagem desc.
    """
    q = f"%{query.upper()}%"
    return conn.execute(
        """SELECT cusip, issuer_name, COUNT(DISTINCT accession_number) AS n_filings
           FROM holdings WHERE UPPER(issuer_name) LIKE ?
           GROUP BY cusip, issuer_name ORDER BY n_filings DESC LIMIT 30""",
        (q,),
    ).fetchall()


def changes_summary_for_filing(
    conn: sqlite3.Connection, accession_number: str
) -> dict:
    """Retorna {NEW: n, INCREASED: n, REDUCED: n, EXITED: n} para um filing."""
    rows = conn.execute(
        "SELECT change_type, COUNT(*) AS n FROM changes WHERE current_filing = ? GROUP BY change_type",
        (accession_number,),
    ).fetchall()
    return {r["change_type"]: r["n"] for r in rows}


def manager_history(conn: sqlite3.Connection, cik: str) -> list[sqlite3.Row]:
    """Histórico de filings da gestora, do mais novo ao mais antigo."""
    return conn.execute(
        """SELECT accession_number, form_type, period_of_report, filed_date,
                  total_value_usd, holdings_count, is_amendment
           FROM filings WHERE cik = ?
           ORDER BY period_of_report DESC""",
        (cik,),
    ).fetchall()
