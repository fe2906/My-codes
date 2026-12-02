"""Pipeline reutilizável: baixa novos 13F, calcula diff, persiste.

Chamado tanto pelo CLI quanto pelo Streamlit. Aceita callback de progresso para
que a UI possa exibir status em tempo real.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

import db
import diff as diff_mod
import edgar
import parser as p13f


@dataclass
class ManagerResult:
    cik: str
    name: str
    slug: str
    new_filings: list[dict]   # [{accession, period, n_holdings, diff_summary}]
    errors: list[str]


@dataclass
class PipelineResult:
    started_at: str
    finished_at: str
    targets: int
    new_filings_total: int
    summary: dict             # {new, increased, reduced, exited}
    per_manager: list[ManagerResult]
    run_id: int | None


ProgressFn = Callable[[str], None]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _emit(progress: ProgressFn | None, msg: str) -> None:
    if progress is not None:
        progress(msg)


def run_for_targets(
    targets: Iterable[sqlite3.Row | dict],   # rows da tabela managers
    conn: sqlite3.Connection,
    client: edgar.EdgarClient,
    limit_per_manager: int = 4,
    progress: ProgressFn | None = None,
) -> PipelineResult:
    started_at = _now_iso()
    targets_list = list(targets)

    run_id = conn.execute(
        "INSERT INTO run_log(started_at, managers_requested) VALUES (?, ?)",
        (started_at, ",".join(t["slug"] for t in targets_list)),
    ).lastrowid
    conn.commit()

    new_filings_total = 0
    summary = {"new": 0, "increased": 0, "reduced": 0, "exited": 0}
    per_manager: list[ManagerResult] = []

    for i, m in enumerate(targets_list, start=1):
        cik, name, slug = m["cik"], m["name"], m["slug"]
        _emit(progress, f"[{i}/{len(targets_list)}] {name} (CIK {cik})")
        mr = ManagerResult(cik=cik, name=name, slug=slug, new_filings=[], errors=[])

        try:
            filings = client.list_13f_filings(cik, limit=limit_per_manager)
        except Exception as e:
            err = f"erro listando filings: {e}"
            mr.errors.append(err)
            _emit(progress, f"  ERR {err}")
            per_manager.append(mr)
            continue

        known = db.known_accessions(conn, cik)
        new_refs = [f for f in filings if f.accession_number not in known]
        if not new_refs:
            _emit(progress, "  (nenhum filing novo)")
            per_manager.append(mr)
            continue

        new_refs.sort(key=lambda f: f.period_of_report)

        for ref in new_refs:
            _emit(progress, f"  + novo {ref.form_type} period={ref.period_of_report}")
            try:
                info_name = client.find_information_table(ref)
                if info_name is None:
                    err = f"info table não encontrada em {ref.accession_number}"
                    mr.errors.append(err)
                    continue
                info_xml = client.fetch_document(ref, info_name)
                rows = p13f.parse_information_table(info_xml, filed_date=ref.filed_date)
                rows = p13f.aggregate_by_position(rows)
            except Exception as e:
                err = f"erro parseando {ref.accession_number}: {e}"
                mr.errors.append(err)
                _emit(progress, f"    ERR {err}")
                continue

            total_val = sum(r.value_usd for r in rows)
            with db.transaction(conn):
                conn.execute(
                    """INSERT INTO filings(accession_number, cik, form_type,
                          filed_date, period_of_report, total_value_usd,
                          holdings_count, is_amendment, fetched_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (ref.accession_number, cik, ref.form_type, ref.filed_date,
                     ref.period_of_report, total_val, len(rows),
                     1 if ref.is_amendment else 0, _now_iso()),
                )
                conn.executemany(
                    """INSERT INTO holdings(accession_number, cusip, issuer_name,
                          class_title, value_usd, shares, sh_prn, put_call,
                          investment_discretion)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [(ref.accession_number, r.cusip, r.issuer_name, r.class_title,
                      r.value_usd, r.shares, r.sh_prn, r.put_call,
                      r.investment_discretion) for r in rows],
                )
            new_filings_total += 1

            prev = db.latest_filing_before(conn, cik, ref.period_of_report)
            diff_summary = {"new": 0, "increased": 0, "reduced": 0, "exited": 0}
            if prev is None:
                _emit(progress, f"    (sem filing anterior; {len(rows)} holdings registradas)")
            else:
                prev_holdings = db.holdings_for(conn, prev["accession_number"])
                changes = diff_mod.compute_changes(prev_holdings, rows)
                with db.transaction(conn):
                    conn.executemany(
                        """INSERT INTO changes(cik, current_filing, previous_filing,
                              period_current, period_previous, cusip, issuer_name,
                              change_type, prev_shares, curr_shares, delta_shares,
                              delta_pct, prev_value_usd, curr_value_usd,
                              delta_value_usd, detected_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        [(cik, ref.accession_number, prev["accession_number"],
                          ref.period_of_report, prev["period_of_report"],
                          c.cusip, c.issuer_name, c.change_type,
                          c.prev_shares, c.curr_shares, c.delta_shares, c.delta_pct,
                          c.prev_value_usd, c.curr_value_usd, c.delta_value_usd,
                          _now_iso()) for c in changes],
                    )
                diff_summary["new"] = sum(1 for c in changes if c.change_type == "NEW")
                diff_summary["increased"] = sum(1 for c in changes if c.change_type == "INCREASED")
                diff_summary["reduced"] = sum(1 for c in changes if c.change_type == "REDUCED")
                diff_summary["exited"] = sum(1 for c in changes if c.change_type == "EXITED")
                for k in summary:
                    summary[k] += diff_summary[k]
                _emit(progress,
                      f"    Δ vs {prev['period_of_report']}: "
                      f"{diff_summary['new']} new, {diff_summary['increased']} inc, "
                      f"{diff_summary['reduced']} red, {diff_summary['exited']} exited")

            mr.new_filings.append({
                "accession": ref.accession_number,
                "period": ref.period_of_report,
                "form_type": ref.form_type,
                "n_holdings": len(rows),
                "diff": diff_summary,
                "previous_period": prev["period_of_report"] if prev else None,
            })

        per_manager.append(mr)

    finished_at = _now_iso()
    conn.execute(
        """UPDATE run_log SET finished_at = ?, managers_checked = ?, new_filings = ?
           WHERE id = ?""",
        (finished_at, len(targets_list), new_filings_total, run_id),
    )
    conn.commit()

    return PipelineResult(
        started_at=started_at,
        finished_at=finished_at,
        targets=len(targets_list),
        new_filings_total=new_filings_total,
        summary=summary,
        per_manager=per_manager,
        run_id=run_id,
    )
