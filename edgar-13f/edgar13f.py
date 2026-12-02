"""CLI principal: edgar13f.

Comandos:
  init                          cria DB e carrega managers.yaml
  list                          lista gestoras configuradas
  verify                        valida cada CIK contra a SEC (existe? tem 13F?)
  add [--name X]                busca gestora na SEC e adiciona ao DB
  remove --slug X               remove gestora do DB
  run [--manager/--managers]    busca novos 13F, calcula diff, gera HTML
  report                        regenera HTML consolidado a partir do DB
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

# Windows console default = cp1252, que não codifica → Δ etc.
# Forçamos UTF-8 no stdout/stderr para o output não quebrar.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import click
import yaml

import db
import edgar
import openfigi
import parser as p13f
import diff as diff_mod
import pipeline
import report as report_mod
import sec_filings
import sec_search


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "13f.db"
CACHE_DIR = ROOT / "cache"
SEARCH_CACHE_DIR = CACHE_DIR / "search"
REPORTS_DIR = ROOT / "reports"
MANAGERS_FILE = ROOT / "managers.yaml"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_managers_yaml() -> list[dict]:
    if not MANAGERS_FILE.exists():
        raise click.ClickException(f"managers.yaml não encontrado em {MANAGERS_FILE}")
    data = yaml.safe_load(MANAGERS_FILE.read_text(encoding="utf-8"))
    return data.get("managers", [])


def _client(user_agent: str | None) -> edgar.EdgarClient:
    return edgar.EdgarClient(
        user_agent=user_agent or edgar.DEFAULT_USER_AGENT,
        cache_dir=CACHE_DIR,
    )


@click.group()
def cli():
    """13F monitoring tool — SEC EDGAR."""


@cli.command()
def init():
    """Cria/atualiza o banco e carrega gestoras de managers.yaml."""
    db.init_db(DB_PATH)
    with db.connect(DB_PATH) as conn, db.transaction(conn):
        for m in _load_managers_yaml():
            db.upsert_manager(conn, str(m["cik"]), m["slug"], m["name"])
    click.echo(f"OK · DB inicializado em {DB_PATH}")
    with db.connect(DB_PATH) as conn:
        for m in db.list_managers(conn):
            click.echo(f"  · {m['slug']:<20} {m['name']}  (CIK {m['cik']})")


@cli.command(name="list")
def list_cmd():
    """Lista gestoras configuradas no DB."""
    with db.connect(DB_PATH) as conn:
        rows = db.list_managers(conn)
    if not rows:
        click.echo("Nenhuma gestora. Rode `python edgar13f.py init` primeiro.")
        return
    for m in rows:
        click.echo(f"{m['slug']:<20} {m['name']:<40} CIK={m['cik']}")


@cli.command()
@click.option("--user-agent", default=None, help="User-Agent customizado para a SEC.")
def verify(user_agent):
    """Valida cada CIK consultando a SEC e mostra 13F mais recente."""
    client = _client(user_agent)
    with db.connect(DB_PATH) as conn:
        managers = db.list_managers(conn)
    if not managers:
        raise click.ClickException("DB vazio. Rode init primeiro.")
    ok = bad = 0
    for m in managers:
        try:
            filings = client.list_13f_filings(m["cik"], limit=1)
            if filings:
                latest = filings[0]
                click.echo(
                    f"OK  {m['slug']:<20} CIK={m['cik']} "
                    f"último 13F={latest.form_type} period={latest.period_of_report} "
                    f"filed={latest.filed_date}"
                )
                ok += 1
            else:
                click.secho(
                    f"WARN {m['slug']:<20} CIK={m['cik']} (sem 13F encontrado)",
                    fg="yellow",
                )
                bad += 1
        except Exception as e:
            click.secho(f"ERR  {m['slug']:<20} CIK={m['cik']} — {e}", fg="red")
            bad += 1
    click.echo(f"\n{ok} OK · {bad} com problema")


@cli.command()
@click.option("--name", "name_query", default=None,
              help="Parte do nome para buscar na SEC.")
@click.option("--user-agent", default=None)
def add(name_query, user_agent):
    """Busca gestora na SEC pelo nome e adiciona ao DB (interativo)."""
    if not name_query:
        name_query = click.prompt("Nome (ou parte) da gestora", type=str)

    ua = user_agent or edgar.DEFAULT_USER_AGENT
    click.echo(f"Buscando '{name_query}' na SEC...")
    try:
        hits = sec_search.search_managers(
            query=name_query, user_agent=ua, cache_dir=SEARCH_CACHE_DIR,
        )
    except Exception as e:
        raise click.ClickException(f"erro na busca: {e}")

    if not hits:
        click.echo("Nenhum filer 13F-HR encontrado pra esse termo.")
        return

    with db.connect(DB_PATH) as conn:
        existing = {m["cik"] for m in db.list_managers(conn)}

    click.echo(f"\n{len(hits)} candidato(s):\n")
    for i, h in enumerate(hits, start=1):
        marker = " ✓ já cadastrada" if h.cik in existing else ""
        click.echo(
            f"  [{i:>2}] {h.name}"
            f"\n       CIK={h.cik}  ·  {h.n_hits} 13Fs  ·  último: {h.last_filed or '—'}"
            f"  ·  slug sugerido: {h.slug_suggestion()}{marker}"
        )
    click.echo("  [ 0] cancelar\n")

    choice = click.prompt("Qual? (número)", type=int, default=0)
    if choice == 0:
        click.echo("Cancelado.")
        return
    if choice < 1 or choice > len(hits):
        raise click.ClickException("número fora do intervalo")
    pick = hits[choice - 1]

    if pick.cik in existing:
        click.secho("Essa gestora já está cadastrada — nada a fazer.", fg="yellow")
        return

    suggested = pick.slug_suggestion()
    slug = click.prompt("Slug", type=str, default=suggested)
    name = click.prompt("Nome de exibição", type=str, default=pick.name)

    with db.connect(DB_PATH) as conn, db.transaction(conn):
        db.upsert_manager(conn, pick.cik, slug, name)
    click.secho(f"OK · {name} (slug={slug}, CIK={pick.cik}) adicionada.", fg="green")


@cli.command()
@click.option("--slug", required=True, help="Slug da gestora a remover.")
@click.option("--yes", is_flag=True, help="Pula confirmação.")
def remove(slug, yes):
    """Remove gestora do DB (não apaga filings já baixados)."""
    with db.connect(DB_PATH) as conn:
        m = db.manager_by_slug(conn, slug)
    if not m:
        raise click.ClickException(f"gestora não encontrada: {slug}")
    if not yes:
        click.confirm(f"Remover {m['name']} (slug={slug}, CIK={m['cik']})?", abort=True)
    with db.connect(DB_PATH) as conn, db.transaction(conn):
        conn.execute("DELETE FROM managers WHERE slug = ?", (slug,))
    click.echo(f"Removida: {slug}")


def _resolve_managers(conn, slugs: list[str] | None):
    if not slugs:
        return list(db.list_managers(conn))
    out = []
    for s in slugs:
        s_norm = s.strip().lower()
        # tenta match por slug
        m = db.manager_by_slug(conn, s_norm)
        if m is None:
            # tenta match parcial por nome (case-insensitive)
            rows = conn.execute(
                "SELECT * FROM managers WHERE LOWER(name) LIKE ?", (f"%{s_norm}%",)
            ).fetchall()
            if len(rows) == 1:
                m = rows[0]
            elif len(rows) > 1:
                names = ", ".join(r["slug"] for r in rows)
                raise click.ClickException(f"Ambíguo: '{s}' → {names}")
        if m is None:
            raise click.ClickException(f"Gestora não encontrada: {s}")
        out.append(m)
    return out


@cli.command()
@click.option("--manager", "manager", default=None,
              help="Slug ou nome de uma gestora (ex: berkshire).")
@click.option("--managers", "managers_csv", default=None,
              help="Lista CSV de slugs (ex: berkshire,citadel,baupost).")
@click.option("--user-agent", default=None)
@click.option("--limit", default=4, show_default=True,
              help="Quantos filings mais recentes verificar por gestora.")
@click.option("--no-report", is_flag=True, help="Pula geração do HTML.")
def run(manager, managers_csv, user_agent, limit, no_report):
    """Busca novos 13F, calcula diff vs trimestre anterior, gera HTML."""
    if manager and managers_csv:
        raise click.ClickException("Use --manager OU --managers, não ambos.")

    slugs = None
    if manager:
        slugs = [manager]
    elif managers_csv:
        slugs = [s.strip() for s in managers_csv.split(",") if s.strip()]

    client = _client(user_agent)

    with db.connect(DB_PATH) as conn:
        targets = _resolve_managers(conn, slugs)
        click.echo(f"[{_now_iso()}] Verificando {len(targets)} gestora(s)...")

        result = pipeline.run_for_targets(
            targets=targets, conn=conn, client=client,
            limit_per_manager=limit,
            progress=lambda msg: click.echo(msg),
        )

    click.echo(f"\n=== Resumo ===")
    click.echo(f"Gestoras verificadas : {result.targets}")
    click.echo(f"Filings novos        : {result.new_filings_total}")
    click.echo(f"Posições novas       : {result.summary['new']}")
    click.echo(f"Aumentos             : {result.summary['increased']}")
    click.echo(f"Reduções             : {result.summary['reduced']}")
    click.echo(f"Exits                : {result.summary['exited']}")

    if no_report:
        return
    today = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out_path = REPORTS_DIR / f"{today}.html"
    report_mod.render_consolidated_report(
        db_path=DB_PATH,
        output_path=out_path,
        run_summary=result.summary,
    )
    click.echo(f"\nHTML gerado: {out_path}")


@cli.command()
@click.option("--out", default=None, help="Caminho do HTML de saída.")
def report(out):
    """Regenera o HTML consolidado a partir do estado atual do DB."""
    out_path = Path(out) if out else (
        REPORTS_DIR / f"{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.html"
    )
    report_mod.render_consolidated_report(
        db_path=DB_PATH, output_path=out_path, run_summary=None,
    )
    click.echo(f"HTML gerado: {out_path}")


@cli.command(name="fetch-ownership")
@click.option("--user-agent", default=None)
@click.option("--days", default=90, show_default=True,
              help="Lookback em dias (filtra por filed_date).")
def fetch_ownership(user_agent, days):
    """Baixa SC 13D/13G recentes pra cada gestora cadastrada."""
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    client = _client(user_agent)

    with db.connect(DB_PATH) as conn:
        managers = db.list_managers(conn)
        known = {r["accession_number"] for r in conn.execute(
            "SELECT accession_number FROM ownership_filings"
        ).fetchall()}

    click.echo(f"Buscando 13D/G desde {since} pra {len(managers)} gestoras "
               f"(já em cache: {len(known)})\n")

    new_count = 0
    for i, m in enumerate(managers, 1):
        click.echo(f"[{i}/{len(managers)}] {m['name']} (CIK {m['cik']})")
        try:
            refs = sec_filings.list_ownership_filings(client, m["cik"], since)
        except Exception as e:
            click.secho(f"  ERR listing: {e}", fg="red")
            continue
        new_refs = [r for r in refs if r.accession_number not in known]
        if not new_refs:
            continue
        for ref in new_refs:
            try:
                doc_name = sec_filings.find_xml_doc(client, ref)
                if not doc_name:
                    continue
                xml = client.fetch_document(ref, doc_name)
                d = sec_filings.parse_13dg(xml)
            except Exception as e:
                click.secho(f"  ERR parse {ref.accession_number}: {e}", fg="red")
                continue
            with db.connect(DB_PATH) as conn, db.transaction(conn):
                conn.execute(
                    """INSERT OR REPLACE INTO ownership_filings(
                      accession_number, filer_cik, filer_name, issuer_name,
                      issuer_cik, cusip, class_title, form_type, filed_date,
                      event_date, shares_owned, percent_class, sole_voting,
                      shared_voting, is_amendment, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (ref.accession_number, m["cik"], m["name"], d.issuer_name,
                     d.issuer_cik, d.cusip, d.class_title, ref.form_type,
                     ref.filed_date, d.event_date, d.shares_owned,
                     d.percent_class, d.sole_voting, d.shared_voting,
                     1 if ref.is_amendment else 0, _now_iso()),
                )
            new_count += 1
            click.echo(f"  + {ref.form_type} {ref.filed_date} → "
                       f"{d.issuer_name or '?'} ({d.percent_class}%)")

    click.echo(f"\nTotal de filings novos: {new_count}")


@cli.command(name="fetch-insider")
@click.option("--user-agent", default=None)
@click.option("--days", default=30, show_default=True,
              help="Lookback em dias.")
@click.option("--top-n", default=200, show_default=True,
              help="Quantos top CUSIPs (por # gestoras) processar.")
def fetch_insider(user_agent, days, top_n):
    """Baixa Form 4 (insider trading) pras top N empresas mais detidas."""
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    client = _client(user_agent)

    # Pega CUSIP → ticker → CIK
    # ticker → CIK vem do company_tickers.json
    try:
        tickers_map = sec_search.load_company_tickers(
            user_agent=client.session.headers["User-Agent"],
            cache_dir=SEARCH_CACHE_DIR,
        )
    except Exception as e:
        raise click.ClickException(f"erro carregando company_tickers: {e}")

    # Top N CUSIPs por # gestoras (só posições à vista)
    with db.connect(DB_PATH) as conn:
        top_cusips = conn.execute(
            """WITH last_filings AS (
                 SELECT f.* FROM filings f
                 JOIN (SELECT cik, MAX(period_of_report) AS p
                       FROM filings WHERE is_amendment = 0 GROUP BY cik) m
                   ON m.cik = f.cik AND m.p = f.period_of_report)
               SELECT h.cusip, MAX(h.issuer_name) AS name,
                      COUNT(DISTINCT lf.cik) AS n_mgrs
               FROM holdings h JOIN last_filings lf
                 ON lf.accession_number = h.accession_number
               WHERE h.put_call IS NULL
               GROUP BY h.cusip ORDER BY n_mgrs DESC LIMIT ?""",
            (top_n,),
        ).fetchall()
        cusip_to_ticker = {
            r["cusip"]: r["ticker"] for r in conn.execute(
                "SELECT cusip, ticker FROM instruments WHERE ticker IS NOT NULL"
            ).fetchall()
        }
        known = {r["accession_number"] for r in conn.execute(
            "SELECT DISTINCT accession_number FROM insider_transactions"
        ).fetchall()}

    # Resolve cusip → cik via ticker
    targets = []
    for row in top_cusips:
        ticker = cusip_to_ticker.get(row["cusip"])
        if not ticker:
            continue
        t = tickers_map.get(ticker.upper())
        if t:
            targets.append((row["cusip"], t.cik, ticker, row["name"], row["n_mgrs"]))

    click.echo(f"{len(targets)} empresas resolvidas pra busca Form 4 "
               f"(de {len(top_cusips)} CUSIPs candidatos). Lookback: {since}\n")

    new_count = 0
    for i, (cusip, cik, ticker, name, n_mgrs) in enumerate(targets, 1):
        click.echo(f"[{i}/{len(targets)}] {ticker} {name} (CIK {cik}, {n_mgrs} gestoras)")
        try:
            refs = sec_filings.list_form4_filings(client, cik, since)
        except Exception as e:
            click.secho(f"  ERR listing: {e}", fg="red")
            continue
        new_refs = [r for r in refs if r.accession_number not in known]
        if not new_refs:
            continue
        for ref in new_refs:
            try:
                doc_name = sec_filings.find_xml_doc(client, ref)
                if not doc_name:
                    continue
                xml = client.fetch_document(ref, doc_name)
                d = sec_filings.parse_form4(xml)
            except Exception as e:
                click.secho(f"  ERR parse {ref.accession_number}: {e}", fg="red")
                continue
            rows_insert = []
            for idx, tx in enumerate(d.transactions):
                value = ((tx.shares or 0) * (tx.price_per_share or 0)) or None
                rows_insert.append((
                    ref.accession_number, idx, 1 if tx.is_derivative else 0,
                    d.issuer_cik or cik, d.issuer_name or name,
                    d.issuer_ticker or ticker,
                    d.reporter_cik, d.reporter_name or "?", d.reporter_relationship,
                    tx.transaction_date or ref.filed_date,
                    tx.transaction_code or "?",
                    tx.security_title, tx.shares, tx.price_per_share, value,
                    tx.shares_after, 1 if tx.direct_ownership else 0,
                    ref.filed_date, _now_iso(),
                ))
            if rows_insert:
                with db.connect(DB_PATH) as conn, db.transaction(conn):
                    conn.executemany(
                        """INSERT OR IGNORE INTO insider_transactions(
                          accession_number, txn_idx, is_derivative,
                          issuer_cik, issuer_name, issuer_ticker,
                          reporter_cik, reporter_name, reporter_relationship,
                          transaction_date, transaction_code, security_title,
                          shares, price_per_share, total_value_usd, shares_after,
                          direct_ownership, filed_date, fetched_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        rows_insert,
                    )
                new_count += len(rows_insert)

    click.echo(f"\nTransações novas: {new_count}")


@cli.command(name="auto-fix-ciks")
@click.option("--user-agent", default=None)
@click.option("--dry-run", is_flag=True, help="Só mostra propostas, não aplica.")
def auto_fix_ciks(user_agent, dry_run):
    """Busca na SEC os CIKs corretos pras gestoras sem filings.

    Match rigoroso:
    - Busca com nome multi-palavra (não termo único genérico).
    - Aceita só se o candidato tem 2+ palavras-chave em comum com original
      (ou todas se a original tem só 1).
    - Pula se o CIK proposto já está cadastrado em outra gestora.
    """
    import time
    client = _client(user_agent)
    ua = client.session.headers["User-Agent"]

    stopwords = {
        "the", "llc", "lp", "inc", "ltd", "co", "corp", "company", "group",
        "management", "capital", "advisors", "advisory", "associates",
        "partners", "asset", "investments", "investment", "fund", "funds",
        "global", "international", "select", "selected", "private", "limited",
        "&", "and", "of", "us", "usa",
    }

    def keywords(name: str) -> set[str]:
        cleaned = name.lower().replace("(", " ").replace(")", " ").replace(",", " ")
        return {
            w.strip(".'") for w in cleaned.split()
            if w.strip(".'") not in stopwords and len(w.strip(".'")) >= 3
        }

    def search_with_retry(query: str, retries: int = 2) -> list:
        for attempt in range(retries + 1):
            try:
                return sec_search.search_managers(
                    query=query, user_agent=ua,
                    cache_dir=SEARCH_CACHE_DIR, limit=15,
                )
            except Exception as e:
                if attempt < retries:
                    time.sleep(2 ** attempt)
                else:
                    raise

    with db.connect(DB_PATH) as conn:
        broken = conn.execute(
            """SELECT m.* FROM managers m
               LEFT JOIN filings f ON f.cik = m.cik
               WHERE f.cik IS NULL
               GROUP BY m.cik ORDER BY m.name"""
        ).fetchall()
        used_ciks = {r["cik"] for r in conn.execute("SELECT cik FROM managers").fetchall()}

    click.echo(f"Tentando corrigir CIKs de {len(broken)} gestoras...\n")
    proposals: list = []
    for m in broken:
        kw = keywords(m["name"])
        if not kw:
            click.secho(f"  - {m['slug']:<22} sem palavras distintivas", fg="yellow")
            continue
        # Usa todas as palavras-chave (até 3 mais longas) numa query multi-word
        terms = sorted(kw, key=len, reverse=True)[:3]
        search_query = " ".join(terms)
        try:
            hits = search_with_retry(search_query)
        except Exception as e:
            click.secho(f"  ERR busca '{m['slug']}' ({search_query}): "
                        f"{str(e)[:80]}", fg="red")
            continue

        # Threshold: 2 keywords matching, OU todas se a original tem só 1
        threshold = min(2, len(kw))
        best = None
        for h in hits:
            if not h.last_filed:
                continue
            if h.cik in used_ciks or h.cik == m["cik"]:
                continue
            h_kw = keywords(h.name)
            overlap = kw & h_kw
            if len(overlap) >= threshold:
                best = h
                break

        if best is None:
            click.secho(f"  - {m['slug']:<22} sem match seguro "
                        f"(query='{search_query}')", fg="yellow")
            continue
        click.secho(
            f"  + {m['slug']:<22} {m['cik']} -> {best.cik}  ({best.name[:55]}, "
            f"{best.n_hits} 13Fs, último {best.last_filed})", fg="green")
        proposals.append((m, best))
        used_ciks.add(best.cik)  # previne dupes nas próximas iterações

    click.echo(f"\n{len(proposals)} substituições propostas.")
    if dry_run or not proposals:
        if dry_run:
            click.echo("(dry-run: não aplico)")
        return

    with db.connect(DB_PATH) as conn:
        for m, best in proposals:
            try:
                with db.transaction(conn):
                    conn.execute(
                        "UPDATE managers SET cik = ?, name = ? WHERE slug = ?",
                        (best.cik, best.name, m["slug"]),
                    )
            except Exception as e:
                click.secho(f"  ERR aplicar '{m['slug']}': {e}", fg="red")
    click.echo(f"\nDB atualizado. Rode `python edgar13f.py run` pra puxar os filings novos.")


@cli.command(name="resolve-tickers")
@click.option("--api-key", default=None,
              help="Chave OpenFIGI (opcional; aumenta rate limit pra 250/min).")
def resolve_tickers(api_key):
    """Resolve CUSIP → ticker + código Bloomberg via OpenFIGI.

    Roda em batch (100 CUSIPs por request) com rate limit. CUSIPs já resolvidos
    são pulados — só processa os novos.
    """
    with db.connect(DB_PATH) as conn:
        n_total, n_ok = openfigi.resolve_all_cusips(
            conn=conn, api_key=api_key,
            rate_limit_jobs_per_min=22 if not api_key else 200,
            progress_cb=click.echo,
        )
    if n_total == 0:
        click.echo("Tudo já está resolvido — nada a fazer.")
    else:
        click.echo(f"\nProcessados: {n_total} · ticker resolvido: {n_ok} "
                   f"({n_ok/n_total*100:.1f}%)")


if __name__ == "__main__":
    cli()
