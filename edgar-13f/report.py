"""Relatório HTML consolidado com 3 abas e autocomplete.

Estratégia:
- Aba "Visão geral" e "Por gestora" renderizadas como HTML estático.
- Aba "Por ativo" usa dados embarcados como JSON + renderização via JS
  (escala pra 20k+ CUSIPs sem inflar o arquivo).
- Autocomplete via `<input list="...">` + `<datalist>` HTML5 nativo.
- BBG ticker mostrado quando disponível (tabela instruments, populada por
  `python edgar13f.py resolve-tickers`).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import analytics
import db


# ---------- formatters ----------

def fmt_usd(v) -> str:
    if v is None:
        return "—"
    sign = "-" if v < 0 else ""
    v = abs(float(v))
    if v >= 1e12:
        return f"{sign}US$ {v/1e12:.2f} tri"
    if v >= 1e9:
        return f"{sign}US$ {v/1e9:.2f} bi"
    if v >= 1e6:
        return f"{sign}US$ {v/1e6:.2f} mi"
    if v >= 1e3:
        return f"{sign}US$ {v/1e3:.1f} k"
    return f"{sign}US$ {v:.0f}"


def fmt_int(v) -> str:
    if v is None:
        return "—"
    return f"{int(v):,}".replace(",", ".")


def fmt_pct(v, signed: bool = True) -> str:
    if v is None:
        return "—"
    fmt = "+.2f" if signed else ".2f"
    return f"{v:{fmt}}%"


def esc(v) -> str:
    if v is None:
        return ""
    return (str(v).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ---------- data assembly ----------

def _collect_assets_data(conn: sqlite3.Connection) -> dict:
    """Monta o objeto JSON com TODOS os ativos detidos por >= 1 gestora.

    Estrutura:
      {
        "assets":    [{c, n, t, b, m, v}],     # cusip, name, ticker, bbg, n_mgrs, value
        "exposures": [[idx, ...]],             # uma linha por (asset, gestora)
        "managers":  {slug: name},
        "asset_index": {cusip: index_in_assets}
      }
    Chaves curtas pra reduzir tamanho.
    """
    # Pega último filing não-amendment de cada gestora
    last_filings = conn.execute(
        """SELECT f.* FROM filings f
           JOIN (SELECT cik, MAX(period_of_report) AS p FROM filings
                 WHERE is_amendment = 0 GROUP BY cik) m
             ON m.cik = f.cik AND m.p = f.period_of_report
           WHERE f.is_amendment = 0"""
    ).fetchall()
    last_acc = {f["accession_number"]: f for f in last_filings}
    last_acc_set = set(last_acc.keys())

    managers = {
        m["cik"]: m for m in conn.execute(
            "SELECT cik, slug, name FROM managers"
        ).fetchall()
    }

    # Agrupar holdings por CUSIP (só posições à vista, não opções)
    holdings = conn.execute(
        f"""SELECT h.* FROM holdings h
           WHERE h.accession_number IN
             ({','.join('?' * len(last_acc_set))})
           AND h.put_call IS NULL""",
        list(last_acc_set),
    ).fetchall() if last_acc_set else []

    # Map: cusip → {name (mais recente), n_mgrs, total_value, exposures}
    assets_map: dict[str, dict] = {}
    for h in holdings:
        f = last_acc.get(h["accession_number"])
        if not f:
            continue
        cik = f["cik"]
        mgr = managers.get(cik)
        if not mgr:
            continue
        cusip = h["cusip"]
        portfolio_total = f["total_value_usd"] or 0
        pct = (h["value_usd"] / portfolio_total * 100.0) if portfolio_total else 0.0

        if cusip not in assets_map:
            assets_map[cusip] = {
                "cusip": cusip,
                "issuer_name": h["issuer_name"],
                "last_period": f["period_of_report"],
                "exposures": [],
                "total_value": 0.0,
                "ciks_seen": set(),
            }
        a = assets_map[cusip]

        # Mantém o issuer_name do filing mais recente
        if f["period_of_report"] > a["last_period"]:
            a["last_period"] = f["period_of_report"]
            a["issuer_name"] = h["issuer_name"]

        a["ciks_seen"].add(cik)
        a["total_value"] += h["value_usd"] or 0.0
        a["exposures"].append({
            "mgr_slug": mgr["slug"],
            "mgr_name": mgr["name"],
            "period": f["period_of_report"],
            "shares": h["shares"],
            "value_usd": h["value_usd"],
            "pct_portfolio": pct,
        })

    # Enriquecer changes (delta) — fazer join com tabela changes pra ÚLTIMO filing de cada
    change_rows = conn.execute(
        f"""SELECT c.cik, c.cusip, c.change_type, c.delta_value_usd, c.delta_pct
           FROM changes c
           WHERE c.current_filing IN
             ({','.join('?' * len(last_acc_set))})""",
        list(last_acc_set),
    ).fetchall() if last_acc_set else []
    chg_idx: dict[tuple, dict] = {
        (r["cik"], r["cusip"]): dict(r) for r in change_rows
    }
    # Encaixa nos exposures
    for cusip, a in assets_map.items():
        for e in a["exposures"]:
            # acha o cik via slug
            cik_for_slug = next(
                (m["cik"] for m in managers.values() if m["slug"] == e["mgr_slug"]),
                None,
            )
            ch = chg_idx.get((cik_for_slug, cusip)) if cik_for_slug else None
            if ch:
                e["change_type"] = ch["change_type"]
                e["delta_value_usd"] = ch["delta_value_usd"]
                e["delta_pct"] = ch["delta_pct"]
            else:
                e["change_type"] = None
                e["delta_value_usd"] = None
                e["delta_pct"] = None

    # Ticker/BBG cache
    inst = {
        r["cusip"]: r for r in conn.execute(
            "SELECT cusip, ticker, bbg_ticker FROM instruments"
        ).fetchall()
    }

    # Ordenar por # gestoras desc, depois por total_value
    assets_list = sorted(
        assets_map.values(),
        key=lambda a: (-len(a["ciks_seen"]), -a["total_value"]),
    )

    out_assets = []
    asset_index = {}
    for i, a in enumerate(assets_list):
        instrument = inst.get(a["cusip"])
        ticker = instrument["ticker"] if instrument else None
        bbg = instrument["bbg_ticker"] if instrument else None
        # Ordenar exposures por % portfolio desc
        a["exposures"].sort(key=lambda e: -(e["pct_portfolio"] or 0))
        out_assets.append({
            "c": a["cusip"],
            "n": a["issuer_name"],
            "t": ticker,
            "b": bbg,
            "m": len(a["ciks_seen"]),
            "v": a["total_value"],
            "e": a["exposures"],
        })
        asset_index[a["cusip"]] = i

    return {
        "assets": out_assets,
        "asset_index": asset_index,
    }


# ---------- HTML / CSS / JS ----------

CSS = """
* { box-sizing: border-box; }
body { font-family: -apple-system, "Segoe UI", Roboto, sans-serif;
       margin: 0; padding: 0; color: #1d1d1f; background: #f5f5f7; }
header { background: #fff; padding: 16px 24px; border-bottom: 1px solid #d2d2d7; }
header h1 { margin: 0; font-size: 20px; }
header .sub { color: #6e6e73; font-size: 12px; margin-top: 4px; }
nav.tabs { background: #fff; padding: 0 24px; border-bottom: 1px solid #d2d2d7;
           display: flex; gap: 4px; position: sticky; top: 0; z-index: 10; }
nav.tabs button { background: none; border: none; padding: 12px 16px; font-size: 14px;
                  cursor: pointer; color: #6e6e73; border-bottom: 2px solid transparent; }
nav.tabs button:hover { color: #1d1d1f; }
nav.tabs button.active { color: #007aff; border-bottom-color: #007aff; font-weight: 600; }
main { padding: 20px 24px; max-width: 1400px; margin: 0 auto; }
.tab-content { display: none; }
.tab-content.active { display: block; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
         gap: 12px; margin-bottom: 20px; }
.card { background: #fff; border-radius: 8px; padding: 14px 16px;
        box-shadow: 0 1px 2px rgba(0,0,0,0.04); }
.card .label { font-size: 11px; color: #6e6e73; text-transform: uppercase;
               letter-spacing: 0.5px; }
.card .value { font-size: 22px; font-weight: 600; margin-top: 4px; }
.card.green .value { color: #007a33; }
.card.red .value { color: #c00000; }
.card.blue .value { color: #0066cc; }
.card.purple .value { color: #6b2c8a; }
.section { background: #fff; border-radius: 8px; padding: 16px;
           margin-bottom: 16px; box-shadow: 0 1px 2px rgba(0,0,0,0.04); }
.section h2 { margin: 0 0 12px; font-size: 16px; }
.section h3 { margin: 16px 0 8px; font-size: 13px; color: #555;
              text-transform: uppercase; letter-spacing: 0.5px; }
table { border-collapse: collapse; width: 100%; font-size: 12px; }
th, td { padding: 6px 8px; text-align: right; border-bottom: 1px solid #f0f0f5; }
th:nth-child(1), td:nth-child(1) { text-align: left; }
th { background: #fafafa; font-weight: 600; color: #555; }
.scroll-table thead th { position: sticky; top: 0; z-index: 1; }
table.sortable th { cursor: pointer; user-select: none; }
table.sortable th:hover { background: #ececef; }
table.sortable th::after { content: ' ↕'; opacity: 0.25; font-size: 10px; }
table.sortable th.sort-asc::after { content: ' ▲'; opacity: 1; color: #007aff; }
table.sortable th.sort-desc::after { content: ' ▼'; opacity: 1; color: #007aff; }
tr:hover { background: #fffbe6; }
.bar-wrap { display: inline-block; width: 100%; max-width: 220px;
            background: #f0f0f5; border-radius: 3px; height: 14px;
            position: relative; vertical-align: middle; }
.bar { height: 100%; border-radius: 3px; background: #007aff; }
.bar-label { position: absolute; right: 4px; top: 0; line-height: 14px;
             font-size: 10px; color: #1d1d1f; }
.bar.green { background: #34c759; }
.bar.red { background: #ff3b30; }
.pill { display: inline-block; padding: 2px 8px; border-radius: 10px;
        font-size: 10px; font-weight: 600; text-transform: uppercase;
        letter-spacing: 0.5px; }
.pill.new { background: #e1efff; color: #0066cc; }
.pill.inc { background: #e3f5e9; color: #007a33; }
.pill.red { background: #ffe9e6; color: #c00000; }
.pill.exit { background: #f3e6ff; color: #6b2c8a; }
.pill.unchanged { background: #f0f0f5; color: #6e6e73; }
.pos { color: #007a33; font-weight: 600; }
.neg { color: #c00000; font-weight: 600; }
.search-row { display: flex; align-items: center; gap: 12px; margin-bottom: 16px;
              flex-wrap: wrap; }
.search-row label { font-size: 12px; color: #6e6e73; font-weight: 600; }
.search-row input { padding: 8px 12px; font-size: 14px; border: 1px solid #d2d2d7;
                    border-radius: 6px; background: #fff; min-width: 360px; }
.search-row .hint { color: #6e6e73; font-size: 11px; font-style: italic; }
.btn-clear { padding: 8px 14px; font-size: 13px; border: 1px solid #d2d2d7;
             background: #fff; border-radius: 6px; cursor: pointer; color: #555; }
.btn-clear:hover { background: #f0f0f5; }
.detail-view { display: none; }
.detail-view.active { display: block; }
.subtabs { display: flex; gap: 4px; border-bottom: 1px solid #e0e0e5;
           margin: 12px 0 8px; }
.subtabs button { background: none; border: none; padding: 6px 12px; font-size: 12px;
                  cursor: pointer; color: #6e6e73; border-bottom: 2px solid transparent; }
.subtabs button.active { color: #007aff; border-bottom-color: #007aff; }
.subtab-content { display: none; }
.subtab-content.active { display: block; }
.scroll-table { max-height: 560px; overflow-y: auto; }
.muted { color: #6e6e73; font-size: 11px; }
.empty { color: #6e6e73; font-style: italic; padding: 12px 0; }
"""

JS = r"""
function showTab(name) {
  document.querySelectorAll('.tab-content').forEach(e => e.classList.remove('active'));
  document.querySelectorAll('nav.tabs button').forEach(e => e.classList.remove('active'));
  document.getElementById('tab-' + name).classList.add('active');
  document.getElementById('btn-' + name).classList.add('active');
}

function showSubtab(scope, name) {
  document.querySelectorAll('.subtab-content[data-scope="' + scope + '"]')
    .forEach(e => e.classList.remove('active'));
  document.querySelectorAll('.subtabs button[data-scope="' + scope + '"]')
    .forEach(e => e.classList.remove('active'));
  const cont = document.getElementById('sub-' + scope + '-' + name);
  const btn  = document.getElementById('btn-sub-' + scope + '-' + name);
  if (cont) cont.classList.add('active');
  if (btn)  btn.classList.add('active');
}

// ----- Por gestora -----
function showManagerBySlug(slug) {
  if (!slug) return;
  document.querySelectorAll('.detail-mgr').forEach(e => e.classList.remove('active'));
  const el = document.getElementById('mgr-' + slug);
  if (el) {
    el.classList.add('active');
    document.getElementById('mgr-status').textContent = '';
  } else {
    document.getElementById('mgr-status').textContent =
      'Gestora não encontrada — selecione da lista.';
  }
}

function onManagerInput(e) {
  const val = e.target.value.trim();
  // Tenta achar por nome exato no datalist
  const opts = document.querySelectorAll('#managers-list option');
  for (const o of opts) {
    if (o.value === val) {
      showManagerBySlug(o.dataset.slug);
      return;
    }
  }
}

// ----- Por ativo -----
const ASSETS = window.ASSETS_DATA.assets;          // array
const ASSET_INDEX = window.ASSETS_DATA.asset_index; // {cusip: idx}

function fmtUSD(v) {
  if (v === null || v === undefined) return '—';
  const sign = v < 0 ? '-' : '';
  v = Math.abs(v);
  if (v >= 1e12) return sign + 'US$ ' + (v/1e12).toFixed(2) + ' tri';
  if (v >= 1e9)  return sign + 'US$ ' + (v/1e9).toFixed(2) + ' bi';
  if (v >= 1e6)  return sign + 'US$ ' + (v/1e6).toFixed(2) + ' mi';
  if (v >= 1e3)  return sign + 'US$ ' + (v/1e3).toFixed(1) + ' k';
  return sign + 'US$ ' + v.toFixed(0);
}
function fmtInt(v) {
  if (v === null || v === undefined) return '—';
  return Math.round(v).toLocaleString('pt-BR').replace(/,/g, '.');
}
function fmtPct(v, signed) {
  if (v === null || v === undefined) return '—';
  return (signed && v >= 0 ? '+' : '') + v.toFixed(2) + '%';
}
function pillFor(ct) {
  if (!ct || ct === 'UNCHANGED') return '<span class="pill unchanged">—</span>';
  const map = {NEW:'new', INCREASED:'inc', REDUCED:'red', EXITED:'exit'};
  const lbl = {NEW:'Nova', INCREASED:'↑', REDUCED:'↓', EXITED:'Exit'};
  return '<span class="pill ' + (map[ct]||'unchanged') + '">' + (lbl[ct]||ct) + '</span>';
}
function escapeHTML(s) {
  if (s === null || s === undefined) return '';
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// ----- Ordenação de tabelas por click no header -----
function sortValue(cell) {
  // Se houver data-sort-value, usa; senão usa textContent
  const v = cell.getAttribute('data-sort-value');
  if (v !== null && v !== '') {
    const n = parseFloat(v);
    return Number.isNaN(n) ? v.toLowerCase() : n;
  }
  const txt = cell.textContent.trim();
  const n = parseFloat(txt.replace(/[^\d.\-]/g, ''));
  return Number.isNaN(n) ? txt.toLowerCase() : n;
}

function sortTable(table, colIdx, asc) {
  const tbody = table.tBodies[0];
  const rows = Array.from(tbody.rows);
  rows.sort((a, b) => {
    const va = sortValue(a.cells[colIdx]);
    const vb = sortValue(b.cells[colIdx]);
    if (va < vb) return asc ? -1 : 1;
    if (va > vb) return asc ? 1 : -1;
    return 0;
  });
  rows.forEach(r => tbody.appendChild(r));
}

function makeSortable(table) {
  if (!table.tHead) return;
  const headers = table.tHead.rows[0].cells;
  for (let i = 0; i < headers.length; i++) {
    const th = headers[i];
    th.addEventListener('click', () => {
      const wasAsc = th.classList.contains('sort-asc');
      Array.from(headers).forEach(h => h.classList.remove('sort-asc', 'sort-desc'));
      const asc = !wasAsc;
      th.classList.add(asc ? 'sort-asc' : 'sort-desc');
      sortTable(table, i, asc);
    });
  }
}

function makeAllSortable() {
  document.querySelectorAll('table.sortable').forEach(makeSortable);
}
window.addEventListener('DOMContentLoaded', makeAllSortable);

function renderAsset(cusip, targetId) {
  targetId = targetId || 'asset-detail';
  const idx = ASSET_INDEX[cusip];
  if (idx === undefined) {
    document.getElementById(targetId).innerHTML =
      '<p class="empty">Ativo não encontrado no DB. As gestoras cadastradas não detêm esse CUSIP.</p>';
    return;
  }
  const a = ASSETS[idx];
  const maxPct = Math.max(...a.e.map(e => e.pct_portfolio || 0), 0.01);
  const longExp = a.e.filter(e => !e.put_call).reduce((s,e) => s + (e.value_usd||0), 0);

  const rows = a.e.map(e => {
    const pct = e.pct_portfolio || 0;
    const barW = Math.min((pct / maxPct) * 100, 100);
    const dvCls = (e.delta_value_usd || 0) > 0 ? 'pos' : (e.delta_value_usd || 0) < 0 ? 'neg' : '';
    const dv = (e.delta_value_usd === null || e.delta_value_usd === undefined) ? '' : e.delta_value_usd;
    const dp = (e.delta_pct === null || e.delta_pct === undefined) ? '' : e.delta_pct;
    return '<tr>' +
      '<td data-sort-value="' + escapeHTML(e.mgr_name) + '">' + escapeHTML(e.mgr_name) + '<br><span class="muted">' + escapeHTML(e.period) + '</span></td>' +
      '<td data-sort-value="' + pct + '"><div class="bar-wrap"><div class="bar" style="width: ' + barW.toFixed(2) + '%"></div><span class="bar-label">' + pct.toFixed(2) + '%</span></div></td>' +
      '<td data-sort-value="' + (e.value_usd || 0) + '">' + fmtUSD(e.value_usd) + '</td>' +
      '<td data-sort-value="' + (e.shares || 0) + '">' + fmtInt(e.shares) + '</td>' +
      '<td data-sort-value="' + (e.change_type || '') + '">' + pillFor(e.change_type) + '</td>' +
      '<td class="' + dvCls + '" data-sort-value="' + dv + '">' + fmtUSD(e.delta_value_usd) + '</td>' +
      '<td data-sort-value="' + dp + '">' + fmtPct(e.delta_pct, true) + '</td>' +
      '</tr>';
  }).join('');

  const bbgLine = a.b ? '<span class="muted">' + escapeHTML(a.b) + '</span> · ' : '';
  const tickerLine = a.t ? '<strong>' + escapeHTML(a.t) + '</strong> · ' : '';

  const html =
    '<h3>' + escapeHTML(a.n) + '</h3>' +
    '<p class="muted">' + tickerLine + bbgLine + 'CUSIP ' + escapeHTML(a.c) + '</p>' +
    '<div class="cards">' +
      '<div class="card blue"><div class="label">Gestoras expostas</div><div class="value">' + a.m + '</div></div>' +
      '<div class="card green"><div class="label">Exposição agregada</div><div class="value">' + fmtUSD(longExp) + '</div></div>' +
      '<div class="card"><div class="label">Último período</div><div class="value">' + escapeHTML(a.e[0]?.period || '-') + '</div></div>' +
    '</div>' +
    '<div class="scroll-table"><table class="sortable" id="' + targetId + '-table">' +
      '<thead><tr><th>Gestora</th><th>% portfólio</th><th>Valor</th><th>Shares</th><th>Mov.</th><th>Δ valor</th><th>Δ shares %</th></tr></thead>' +
      '<tbody>' + rows + '</tbody>' +
    '</table></div>';
  document.getElementById(targetId).innerHTML = html;
  const tbl = document.getElementById(targetId + '-table');
  if (tbl) makeSortable(tbl);
}

function onAssetInput(e) {
  // Só dispara render quando o valor EXATAMENTE igual a uma opção do datalist
  // (i.e., o usuário selecionou uma opção). Enquanto digita, o datalist nativo
  // do browser filtra as sugestões. Não sobrescrevemos a entrada do usuário.
  const val = e.target.value;
  const opts = document.querySelectorAll('#assets-list option');
  for (const o of opts) {
    if (o.value === val) {
      renderAsset(o.dataset.cusip);
      return;
    }
  }
}

function clearAssetInput() {
  const inp = document.getElementById('asset-input');
  inp.value = '';
  inp.focus();
  document.getElementById('asset-detail').innerHTML =
    '<p class="empty">Digite parte do nome (NVIDIA), ticker (NVDA) ou CUSIP e selecione da lista.</p>';
}

function clearManagerInput() {
  const inp = document.getElementById('mgr-input');
  inp.value = '';
  inp.focus();
  document.querySelectorAll('.detail-mgr').forEach(e => e.classList.remove('active'));
  document.getElementById('mgr-status').textContent = 'Selecione uma gestora.';
}
"""


def _td(display: str, sort_value=None, css_class: str = "") -> str:
    """Célula de tabela com data-sort-value opcional pra ordenação numérica."""
    attrs = []
    if css_class:
        attrs.append(f'class="{css_class}"')
    if sort_value is not None and sort_value != "":
        attrs.append(f'data-sort-value="{esc(sort_value)}"')
    attr_str = (" " + " ".join(attrs)) if attrs else ""
    return f'<td{attr_str}>{display}</td>'


def _pill(change_type: str | None) -> str:
    if not change_type or change_type == "UNCHANGED":
        return '<span class="pill unchanged">—</span>'
    cls_map = {"NEW": "new", "INCREASED": "inc", "REDUCED": "red", "EXITED": "exit"}
    label_map = {"NEW": "Nova", "INCREASED": "↑", "REDUCED": "↓", "EXITED": "Exit"}
    return f'<span class="pill {cls_map.get(change_type, "unchanged")}">{label_map.get(change_type, change_type)}</span>'


def _bar(pct: float, max_pct: float = 100.0, css_class: str = "") -> str:
    width = max(0.0, min((pct / max(max_pct, 0.01)) * 100.0, 100.0))
    return (f'<div class="bar-wrap"><div class="bar {css_class}" '
            f'style="width: {width:.2f}%"></div>'
            f'<span class="bar-label">{pct:.2f}%</span></div>')


# ---------- builders por seção ----------

def _build_overview(conn: sqlite3.Connection, run_summary: dict | None) -> str:
    n_mgr = conn.execute("SELECT COUNT(*) AS n FROM managers").fetchone()["n"]
    n_fil = conn.execute("SELECT COUNT(*) AS n FROM filings").fetchone()["n"]
    n_changes = conn.execute("SELECT COUNT(*) AS n FROM changes").fetchone()["n"]
    n_inst_with_ticker = conn.execute(
        "SELECT COUNT(*) AS n FROM instruments WHERE ticker IS NOT NULL"
    ).fetchone()["n"]
    last_run = conn.execute(
        "SELECT * FROM run_log ORDER BY id DESC LIMIT 1"
    ).fetchone()

    last_run_html = ""
    if last_run:
        last_run_html = (
            f"<div class='muted'>Último run: {last_run['started_at'][:16].replace('T',' ')} "
            f"· {last_run['managers_checked']} gestoras checadas "
            f"· {last_run['new_filings']} filings novos</div>"
        )

    cards = f"""
    <div class="cards">
      <div class="card"><div class="label">Gestoras</div><div class="value">{n_mgr}</div></div>
      <div class="card"><div class="label">Filings no DB</div><div class="value">{n_fil}</div></div>
      <div class="card blue"><div class="label">Mudanças registradas</div><div class="value">{n_changes}</div></div>
      <div class="card"><div class="label">Tickers BBG resolvidos</div><div class="value">{n_inst_with_ticker}</div></div>
    </div>
    """

    if run_summary:
        s = run_summary
        cards += f"""
        <h3>Movimentos do último run</h3>
        <div class="cards">
          <div class="card blue"><div class="label">Novas</div><div class="value">{s.get('new', 0)}</div></div>
          <div class="card green"><div class="label">Aumentos</div><div class="value">{s.get('increased', 0)}</div></div>
          <div class="card red"><div class="label">Reduções</div><div class="value">{s.get('reduced', 0)}</div></div>
          <div class="card purple"><div class="label">Exits</div><div class="value">{s.get('exited', 0)}</div></div>
        </div>"""

    # 1 linha por gestora: o filing mais recente de cada (prioriza não-amendment).
    # Inclui gestoras cadastradas sem filings (aparecem com "—").
    recent = conn.execute(
        """
        WITH ranked AS (
            SELECT f.*,
                   ROW_NUMBER() OVER (
                     PARTITION BY f.cik
                     ORDER BY f.period_of_report DESC, f.is_amendment ASC,
                              f.fetched_at DESC
                   ) AS rn
            FROM filings f
        )
        SELECT m.name, m.slug, r.form_type, r.period_of_report, r.filed_date,
               r.total_value_usd, r.holdings_count
        FROM managers m
        LEFT JOIN ranked r ON r.cik = m.cik AND r.rn = 1
        ORDER BY
          CASE WHEN r.period_of_report IS NULL THEN 1 ELSE 0 END,
          r.period_of_report DESC, m.name
        """
    ).fetchall()
    rec_html = ""
    n_with = sum(1 for r in recent if r["period_of_report"])
    if recent:
        rows = []
        for r in recent:
            period = r["period_of_report"]
            filed = r["filed_date"]
            rows.append(
                "<tr>"
                + _td(esc(r['name']))
                + _td(f"<span class='muted'>{esc(r['slug'])}</span>", r['slug'])
                + _td(esc(r['form_type']) if period else '—')
                + _td(esc(period) if period else '—', period or "")
                + _td(esc(filed) if filed else '—', filed or "")
                + _td(fmt_int(r['holdings_count']), r['holdings_count'])
                + _td(fmt_usd(r['total_value_usd']), r['total_value_usd'])
                + "</tr>"
            )
        rec_html = f"""
        <h3>Última filing por gestora
          <span class='muted' style='font-weight:400'>
            ({n_with}/{len(recent)} com filings no DB; clique nos headers pra ordenar)
          </span></h3>
        <div class="scroll-table" style="max-height: 700px"><table class="sortable">
          <thead><tr><th>Gestora</th><th>Slug</th><th>Form</th><th>Período</th>
                     <th>Filed</th><th>Posições</th><th>Portfolio 13F</th></tr></thead>
          <tbody>{''.join(rows)}</tbody>
        </table></div>"""

    return f"""
    <div id="tab-overview" class="tab-content active">
      <div class="section">
        <h2>Visão geral</h2>
        {last_run_html}
        {cards}
        {rec_html}
      </div>
    </div>"""


def _build_manager_detail(
    conn: sqlite3.Connection, manager_row: sqlite3.Row,
    instruments_map: dict, top_n: int = 30,
) -> str:
    filing, holdings = analytics.portfolio_snapshot(conn, manager_row["cik"], top_n=top_n)
    if filing is None:
        return f"""
        <div id="mgr-{esc(manager_row['slug'])}" class="detail-view detail-mgr">
          <p class="empty">Nenhum filing no DB para {esc(manager_row['name'])}.</p>
        </div>"""

    portfolio_total = filing["total_value_usd"] or 0
    max_pct = max((h.pct_portfolio for h in holdings), default=1.0)
    if max_pct < 1.0:
        max_pct = 1.0

    rows_html = []
    for h in holdings:
        inst = instruments_map.get(h.cusip, {})
        ticker = inst.get("ticker") or ""
        bbg = inst.get("bbg_ticker") or ""
        sub = []
        if ticker:
            sub.append(f"<strong>{esc(ticker)}</strong>")
        sub.append(esc(h.cusip))
        if bbg:
            sub.append(esc(bbg))
        if h.put_call:
            sub.append(esc(h.put_call))
        subline = " · ".join(sub)

        dv_cls = ("pos" if (h.delta_value_usd or 0) > 0
                  else "neg" if (h.delta_value_usd or 0) < 0 else "")
        dp_cls = ("pos" if (h.delta_pct or 0) > 0
                  else "neg" if (h.delta_pct or 0) < 0 else "")
        rows_html.append(
            "<tr>"
            + _td(f"{esc(h.issuer_name)}<br><span class='muted'>{subline}</span>",
                  h.issuer_name)
            + _td(_bar(h.pct_portfolio, max_pct=max_pct), h.pct_portfolio)
            + _td(fmt_usd(h.value_usd), h.value_usd)
            + _td(fmt_int(h.shares), h.shares)
            + _td(_pill(h.change_type), h.change_type or "")
            + _td(fmt_usd(h.delta_value_usd), h.delta_value_usd, dv_cls)
            + _td(fmt_pct(h.delta_pct), h.delta_pct, dp_cls)
            + "</tr>"
        )

    holdings_html = f"""
    <h3>Top {len(holdings)} posições (% portfólio 13F)</h3>
    <div class="scroll-table"><table class="sortable">
      <thead><tr><th>Empresa</th><th>% portfólio</th><th>Valor</th>
                 <th>Shares</th><th>Mov.</th><th>Δ valor</th><th>Δ shares %</th></tr></thead>
      <tbody>{''.join(rows_html)}</tbody>
    </table></div>"""

    # Movimentos por bucket
    changes = conn.execute(
        """SELECT * FROM changes WHERE current_filing = ?
           ORDER BY ABS(COALESCE(delta_value_usd, 0)) DESC""",
        (filing["accession_number"],),
    ).fetchall()
    buckets = {"NEW": [], "INCREASED": [], "REDUCED": [], "EXITED": []}
    for c in changes:
        if c["change_type"] in buckets:
            buckets[c["change_type"]].append(c)

    scope = f"mgr-{manager_row['slug']}"
    subtab_buttons, subtab_contents = [], []
    bucket_labels = [
        ("NEW", "Novas", "new"), ("INCREASED", "Aumentos", "inc"),
        ("REDUCED", "Reduções", "red"), ("EXITED", "Exits", "exit"),
    ]
    for i, (bk, label, css) in enumerate(bucket_labels):
        active = "active" if i == 0 else ""
        n_items = len(buckets[bk])
        subtab_buttons.append(
            f'<button id="btn-sub-{scope}-{bk}" data-scope="{scope}" '
            f'class="{active}" onclick="showSubtab(\'{scope}\', \'{bk}\')">'
            f'{label} ({n_items})</button>'
        )
        rows_b = []
        for c in buckets[bk][:30]:
            delta_pct_portfolio = ((c["delta_value_usd"] or 0) / portfolio_total * 100.0
                                   if portfolio_total else 0.0)
            inst = instruments_map.get(c["cusip"], {})
            ticker = inst.get("ticker") or ""
            sub = []
            if ticker:
                sub.append(f"<strong>{esc(ticker)}</strong>")
            sub.append(esc(c["cusip"]))
            subline = " · ".join(sub)
            rows_b.append(
                "<tr>"
                + _td(f"{esc(c['issuer_name'])}<br><span class='muted'>{subline}</span>",
                      c['issuer_name'])
                + _td(fmt_int(c['prev_shares']), c['prev_shares'])
                + _td(fmt_int(c['curr_shares']), c['curr_shares'])
                + _td(fmt_int(c['delta_shares']), c['delta_shares'])
                + _td(fmt_pct(c['delta_pct']), c['delta_pct'])
                + _td(fmt_usd(c['delta_value_usd']), c['delta_value_usd'])
                + _td(fmt_pct(delta_pct_portfolio), delta_pct_portfolio)
                + "</tr>"
            )
        content = (f"""<table class="sortable">
              <thead><tr><th>Empresa</th><th>Antes</th><th>Agora</th>
                         <th>Δ shares</th><th>Δ shares %</th>
                         <th>Δ valor</th><th>Δ % portfólio</th></tr></thead>
              <tbody>{''.join(rows_b)}</tbody></table>"""
                   if rows_b else '<p class="empty">— sem registros —</p>')
        subtab_contents.append(
            f'<div id="sub-{scope}-{bk}" class="subtab-content {active}" '
            f'data-scope="{scope}"><div class="scroll-table">{content}</div></div>'
        )

    movements_html = f"""
    <h3>Movimentos vs trimestre anterior</h3>
    <div class="subtabs">{''.join(subtab_buttons)}</div>
    {''.join(subtab_contents)}"""

    return f"""
    <div id="mgr-{esc(manager_row['slug'])}" class="detail-view detail-mgr">
      <div class="cards">
        <div class="card"><div class="label">Período</div><div class="value">{esc(filing['period_of_report'])}</div></div>
        <div class="card"><div class="label">Posições</div><div class="value">{fmt_int(filing['holdings_count'])}</div></div>
        <div class="card"><div class="label">Portfolio 13F</div><div class="value">{fmt_usd(filing['total_value_usd'])}</div></div>
        <div class="card"><div class="label">Filed</div><div class="value">{esc(filing['filed_date'])}</div></div>
      </div>
      {holdings_html}
      {movements_html}
    </div>"""


def _build_managers_tab(conn: sqlite3.Connection, instruments_map: dict) -> str:
    managers = conn.execute(
        """SELECT m.* FROM managers m
           WHERE EXISTS (SELECT 1 FROM filings f WHERE f.cik = m.cik)
           ORDER BY m.name"""
    ).fetchall()
    if not managers:
        return """
        <div id="tab-managers" class="tab-content">
          <div class="section"><p class="empty">Sem gestoras com filings no DB. Rode `python edgar13f.py run`.</p></div>
        </div>"""

    options = "\n".join(
        f'<option value="{esc(m["name"])}" data-slug="{esc(m["slug"])}">{esc(m["slug"])}</option>'
        for m in managers
    )
    details_list = [_build_manager_detail(conn, m, instruments_map) for m in managers]
    details_list[0] = details_list[0].replace(
        'class="detail-view detail-mgr"', 'class="detail-view detail-mgr active"', 1
    )
    details = "\n".join(details_list)
    first_name = managers[0]["name"]

    return f"""
    <div id="tab-managers" class="tab-content">
      <div class="section">
        <div class="search-row">
          <label>Gestora:</label>
          <input id="mgr-input" list="managers-list" placeholder="Digite parte do nome..."
                 value="{esc(first_name)}" oninput="onManagerInput(event)"
                 onfocus="this.select()" autocomplete="off">
          <button type="button" onclick="clearManagerInput()" class="btn-clear">Limpar</button>
          <span class="hint" id="mgr-status">({len(managers)} gestoras com filings)</span>
        </div>
        <datalist id="managers-list">{options}</datalist>
        {details}
      </div>
    </div>"""


def _build_ownership_tab(conn: sqlite3.Connection) -> str:
    """Aba "Compras ≥5%" — Schedule 13D / 13G recentes."""
    rows_db = conn.execute(
        """SELECT of.*, m.slug AS filer_slug
           FROM ownership_filings of
           LEFT JOIN managers m ON m.cik = of.filer_cik
           ORDER BY of.filed_date DESC, of.fetched_at DESC"""
    ).fetchall()

    if not rows_db:
        return """
        <div id="tab-ownership" class="tab-content">
          <div class="section"><p class="empty">
            Sem 13D/G no DB. Rode <code>python edgar13f.py fetch-ownership</code>.
          </p></div>
        </div>"""

    # Agrega métricas
    n_total = len(rows_db)
    n_13d = sum(1 for r in rows_db if "13D" in r["form_type"])
    n_13g = sum(1 for r in rows_db if "13G" in r["form_type"])

    rows_html = []
    for r in rows_db:
        form = r["form_type"]
        pill_cls = "exit" if "13D" in form else "inc"   # 13D activist=roxo, 13G passive=verde
        pill_label = "13D" if "13D/A" not in form and "13D" in form else (
                     "13D/A" if "13D/A" in form else
                     "13G/A" if "13G/A" in form else "13G")
        rows_html.append(
            "<tr>"
            + _td(esc(r["filed_date"]) or "—", r["filed_date"])
            + _td(esc(r["filer_name"]) +
                  (f"<br><span class='muted'>{esc(r['filer_slug'])}</span>"
                   if r["filer_slug"] else ""),
                  r["filer_name"])
            + _td(esc(r["issuer_name"] or "—"), r["issuer_name"] or "")
            + _td(f"<span class='pill {pill_cls}'>{esc(pill_label)}</span>", form)
            + _td(esc(r["cusip"] or "—"), r["cusip"] or "")
            + _td(fmt_int(r["shares_owned"]), r["shares_owned"])
            + _td(fmt_pct(r["percent_class"], signed=False), r["percent_class"])
            + _td(esc(r["event_date"] or "—"), r["event_date"] or "")
            + "</tr>"
        )

    return f"""
    <div id="tab-ownership" class="tab-content">
      <div class="section">
        <h2>Compras ≥5% — Schedule 13D / 13G</h2>
        <p class="muted">Gestoras que ultrapassaram 5% do capital de uma empresa.
          <strong>13D</strong> = ativista (intenção de influenciar gestão);
          <strong>13G</strong> = passivo. Sufixo "/A" = amendment.</p>
        <div class="cards">
          <div class="card"><div class="label">Total filings</div><div class="value">{n_total}</div></div>
          <div class="card purple"><div class="label">13D (ativista)</div><div class="value">{n_13d}</div></div>
          <div class="card green"><div class="label">13G (passivo)</div><div class="value">{n_13g}</div></div>
        </div>
        <div class="scroll-table" style="max-height: 700px"><table class="sortable">
          <thead><tr>
            <th>Filed</th><th>Gestora</th><th>Empresa (issuer)</th><th>Form</th>
            <th>CUSIP</th><th>Shares</th><th>% do capital</th><th>Evento</th>
          </tr></thead>
          <tbody>{''.join(rows_html)}</tbody>
        </table></div>
      </div>
    </div>"""


def _build_insider_tab(conn: sqlite3.Connection) -> str:
    """Aba "Insider Trading" — Form 4 transactions."""
    rows_db = conn.execute(
        """SELECT * FROM insider_transactions
           ORDER BY transaction_date DESC, total_value_usd DESC"""
    ).fetchall()

    if not rows_db:
        return """
        <div id="tab-insider" class="tab-content">
          <div class="section"><p class="empty">
            Sem Form 4 no DB. Rode <code>python edgar13f.py fetch-insider</code>.
          </p></div>
        </div>"""

    n_total = len(rows_db)
    n_buy = sum(1 for r in rows_db if r["transaction_code"] == "P")
    n_sell = sum(1 for r in rows_db if r["transaction_code"] == "S")
    total_buy_value = sum(r["total_value_usd"] or 0
                          for r in rows_db if r["transaction_code"] == "P")
    total_sell_value = sum(r["total_value_usd"] or 0
                           for r in rows_db if r["transaction_code"] == "S")

    code_labels = {
        "P": ("Compra", "inc"), "S": ("Venda", "red"),
        "M": ("Exer", "unchanged"), "A": ("Grant", "unchanged"),
        "G": ("Gift", "unchanged"), "X": ("Conv", "unchanged"),
        "F": ("Tax", "unchanged"), "D": ("Disp", "unchanged"),
        "I": ("DI Acq", "unchanged"), "J": ("Other", "unchanged"),
    }

    rows_html = []
    for r in rows_db:
        code = r["transaction_code"]
        label, pill_cls = code_labels.get(code, (code, "unchanged"))
        rows_html.append(
            "<tr>"
            + _td(esc(r["transaction_date"]), r["transaction_date"])
            + _td(esc(r["issuer_ticker"] or "—") + "<br>"
                  + f"<span class='muted'>{esc(r['issuer_name'])}</span>",
                  r["issuer_ticker"] or r["issuer_name"])
            + _td(esc(r["reporter_name"]) +
                  (f"<br><span class='muted'>{esc(r['reporter_relationship'])}</span>"
                   if r["reporter_relationship"] else ""),
                  r["reporter_name"])
            + _td(f"<span class='pill {pill_cls}'>{esc(label)} ({code})</span>", code)
            + _td(esc(r["security_title"] or "—"))
            + _td(fmt_int(r["shares"]), r["shares"])
            + _td(fmt_usd(r["price_per_share"]) if r["price_per_share"] else "—",
                  r["price_per_share"])
            + _td(fmt_usd(r["total_value_usd"]), r["total_value_usd"])
            + _td(esc(r["filed_date"]), r["filed_date"])
            + "</tr>"
        )

    return f"""
    <div id="tab-insider" class="tab-content">
      <div class="section">
        <h2>Insider Trading — Form 4</h2>
        <p class="muted">Transações de diretores/oficiais/10%-owners com ações da
          própria empresa. Códigos relevantes: <strong>P</strong> = compra,
          <strong>S</strong> = venda, <strong>M</strong> = exercício de opções.</p>
        <div class="cards">
          <div class="card"><div class="label">Total transações</div><div class="value">{n_total}</div></div>
          <div class="card green"><div class="label">Compras (P)</div><div class="value">{n_buy}</div></div>
          <div class="card red"><div class="label">Vendas (S)</div><div class="value">{n_sell}</div></div>
          <div class="card green"><div class="label">Valor compras</div><div class="value">{fmt_usd(total_buy_value)}</div></div>
          <div class="card red"><div class="label">Valor vendas</div><div class="value">{fmt_usd(total_sell_value)}</div></div>
        </div>
        <div class="scroll-table" style="max-height: 700px"><table class="sortable">
          <thead><tr>
            <th>Data</th><th>Empresa</th><th>Insider</th><th>Tipo</th>
            <th>Security</th><th>Shares</th><th>Preço</th>
            <th>Valor (USD)</th><th>Filed</th>
          </tr></thead>
          <tbody>{''.join(rows_html)}</tbody>
        </table></div>
      </div>
    </div>"""


def _build_assets_tab(assets_data: dict) -> str:
    """Tab "Por ativo": só metadata pré-renderizada; conteúdo via JS."""
    n_assets = len(assets_data["assets"])
    if n_assets == 0:
        return """
        <div id="tab-assets" class="tab-content">
          <div class="section"><p class="empty">Sem ativos no DB. Rode `python edgar13f.py run`.</p></div>
        </div>"""

    # Datalist com TODOS os ativos: "TICKER · NOME" como value
    options = []
    for a in assets_data["assets"]:
        parts = []
        if a["t"]:
            parts.append(a["t"])
        parts.append(a["n"])
        if a["b"]:
            parts.append(a["b"])
        label = " · ".join(parts)
        # value = label completo; data-cusip pra identificação única
        options.append(
            f'<option value="{esc(label)}" data-cusip="{esc(a["c"])}">'
            f'{a["m"]} gestoras</option>'
        )

    first = assets_data["assets"][0]
    first_label_parts = [first["t"]] if first["t"] else []
    first_label_parts.append(first["n"])
    if first["b"]:
        first_label_parts.append(first["b"])
    first_label = " · ".join(first_label_parts)

    return f"""
    <div id="tab-assets" class="tab-content">
      <div class="section">
        <div class="search-row">
          <label>Ativo:</label>
          <input id="asset-input" list="assets-list"
                 placeholder="Digite ticker (NVDA), nome (NVIDIA) ou CUSIP..."
                 value="{esc(first_label)}" oninput="onAssetInput(event)"
                 onfocus="this.select()" autocomplete="off">
          <button type="button" onclick="clearAssetInput()" class="btn-clear">Limpar</button>
          <span class="hint">({n_assets} ativos detidos por gestoras cadastradas)</span>
        </div>
        <datalist id="assets-list">{''.join(options)}</datalist>
        <div id="asset-detail"></div>
      </div>
    </div>
    <script>
      window.addEventListener('DOMContentLoaded', function() {{
        renderAsset({json.dumps(first["c"])});
      }});
    </script>"""


# ---------- entry point ----------

def render_consolidated_report(
    db_path: Path,
    output_path: Path,
    run_summary: dict | None = None,
    **kwargs,                # ignora kwargs legados (n_top_assets)
) -> Path:
    """Renderiza o relatório HTML consolidado (3 abas) a partir do DB."""
    with db.connect(db_path) as conn:
        # Cache de instruments (ticker/BBG) para os builders
        instruments_map = {
            r["cusip"]: {"ticker": r["ticker"], "bbg_ticker": r["bbg_ticker"]}
            for r in conn.execute(
                "SELECT cusip, ticker, bbg_ticker FROM instruments"
            ).fetchall()
        }

        overview = _build_overview(conn, run_summary)
        managers_tab = _build_managers_tab(conn, instruments_map)
        assets_data = _collect_assets_data(conn)
        assets_tab = _build_assets_tab(assets_data)
        ownership_tab = _build_ownership_tab(conn)
        insider_tab = _build_insider_tab(conn)

    # Serialize assets data (compact JSON)
    assets_json = json.dumps(assets_data, ensure_ascii=False, separators=(",", ":"))

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    html = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>edgar13f — Relatório {now}</title>
<style>{CSS}</style>
</head>
<body>
<header>
  <h1>edgar13f — Relatório consolidado</h1>
  <div class="sub">Gerado em {now} · % portfólio 13F (soma das posições do filing, não AUM real)</div>
</header>
<nav class="tabs">
  <button id="btn-overview" class="active" onclick="showTab('overview')">Visão geral</button>
  <button id="btn-managers" onclick="showTab('managers')">Por gestora</button>
  <button id="btn-assets" onclick="showTab('assets')">Por ativo</button>
  <button id="btn-ownership" onclick="showTab('ownership')">Compras ≥5%</button>
  <button id="btn-insider" onclick="showTab('insider')">Insider Trading</button>
</nav>
<main>
  {overview}
  {managers_tab}
  {assets_tab}
  {ownership_tab}
  {insider_tab}
</main>
<script>
  window.ASSETS_DATA = {assets_json};
</script>
<script>{JS}</script>
</body>
</html>"""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    return output_path


# ---------- compat layer ----------

@dataclass
class ManagerSection:
    manager_name: str
    current_filing: str
    period_current: str
    period_previous: str | None
    buckets: dict


def render_html(*args, **kwargs):
    """Compat com chamadas antigas — redireciona pro novo formato."""
    output_path = kwargs.get("output_path") or args[-1]
    db_path = Path(output_path).parent.parent / "13f.db"
    if not db_path.exists():
        db_path = Path(__file__).resolve().parent / "13f.db"
    return render_consolidated_report(
        db_path=db_path, output_path=Path(output_path),
        run_summary=kwargs.get("updates_summary"),
    )
