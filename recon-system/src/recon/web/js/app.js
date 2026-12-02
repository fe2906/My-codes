/* =========================================================================
   Recon System - front (JavaScript puro, sem build). Conversa com /api e
   renderiza a conciliação 3-vias (ADM x Sistema x Broker).
   ========================================================================= */
"use strict";

const $ = (s) => document.querySelector(s);

// fetch robusto: distingue falha de rede de erro HTTP e sempre devolve mensagem útil
async function api(p) {
  let r;
  try {
    r = await fetch(p);
  } catch (netErr) {
    throw new Error("Sem conexão com o servidor (pode estar iniciando). Tente de novo em alguns segundos.");
  }
  if (!r.ok) {
    let detail = r.statusText || ("HTTP " + r.status);
    try { const j = await r.json(); detail = j.detail || JSON.stringify(j); }
    catch { try { const t = await r.text(); if (t) detail = t; } catch { } }
    throw new Error("HTTP " + r.status + ": " + detail);
  }
  return r.json();
}

const state = { funds: [] };

// ---------- formatação ----------
const NADA = "&mdash;";
const fmtN = (v, dec = 2) => (v === null || v === undefined) ? NADA
  : Number(v).toLocaleString("pt-BR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
const fmtQ = (v) => (v === null || v === undefined) ? NADA
  : Number(v).toLocaleString("pt-BR", { maximumFractionDigits: 0 });
// escapa também aspas: o texto também vai para atributos (title="...")
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ---------- bootstrap ----------
async function init() {
  try {
    state.funds = await api("/api/funds");
    $("#fund").innerHTML = state.funds.map(f => `<option value="${esc(f.key)}">${esc(f.label)}</option>`).join("");
    const dd = await api("/api/default-date");
    $("#date").value = dd.date;
    $("#foot-status").textContent = "online";
  } catch (e) {
    $("#foot-status").textContent = "offline";
  }
  $("#run").addEventListener("click", run);
}

async function run() {
  const fund = $("#fund").value, date = $("#date").value;
  const btn = $("#run"); btn.disabled = true;
  $("#content").innerHTML = `<div class="loader"><div class="spin"></div> Conciliando ${esc(fund)} em ${esc(date)}...</div>`;
  try {
    const data = await api(`/api/reconciliation?fund=${encodeURIComponent(fund)}&date=${encodeURIComponent(date)}`);
    render(data);
  } catch (e) {
    const msg = (e && e.message) ? e.message : String(e);
    $("#content").innerHTML = `<div class="errbox">
      <b>Erro na conciliação.</b><br>${esc(msg)}
      <div style="margin-top:12px"><button class="btn" id="retry">&#8635; Tentar de novo</button></div>
    </div>`;
    const rb = $("#retry"); if (rb) rb.addEventListener("click", run);
  } finally {
    btn.disabled = false;
  }
}

// ---------- render ----------
function render(d) {
  const parts = [];
  parts.push(banner(d));
  if (d.errors && d.errors.length) {
    parts.push(`<div class="errbox" style="margin-bottom:16px"><b>Aviso:</b> ${d.errors.map(esc).join("<br>")}</div>`);
  }
  parts.push(sources(d.sources));
  parts.push(kpis(d.kpis));
  for (const cl of d.classes) parts.push(section(cl, d.fund));
  if (d.summary && d.summary.length) parts.push(summary(d.summary));
  parts.push(`<div class="foot-note">Gerado em ${esc(d.generated_at)} &middot; entidade no sistema: <b>${esc(d.fund.entity)}</b></div>`);
  $("#content").innerHTML = parts.join("");

  // toggles "só divergências" (aplica já na carga, pois vem marcado quando há divergência)
  document.querySelectorAll(".toggle input").forEach(cb => {
    const apply = () => {
      cb.closest(".section").querySelectorAll("tbody tr").forEach(tr => {
        tr.style.display = (cb.checked && !tr.classList.contains("isdiff")) ? "none" : "";
      });
    };
    cb.addEventListener("change", apply);
    apply();
  });
}

function banner(d) {
  const ok = d.sources.adm.ok && d.sources.system.ok;
  const cls = !ok ? "bad" : (d.n_diff_total === 0 ? "ok" : "bad");
  const txt = !ok ? "Fontes indisponíveis &mdash; veja abaixo"
    : (d.n_diff_total === 0 ? "Carteira conciliada &mdash; sem divergências" : "Divergências encontradas");
  return `<div class="banner ${cls}"><span class="dot"></span><span>${esc(d.fund.label)} &middot; ${esc(d.date)} &middot; ${txt}</span>
    <span class="count">${d.n_diff_total} divergência(s)</span></div>`;
}

function sources(s) {
  // o texto é montado sem entidades HTML e escapado uma única vez
  const item = (label, info) => {
    const ok = info && info.ok;
    let meta = "";
    if (ok) {
      if (info.entity) meta = "entidade: " + info.entity;
      else if (info.account) {
        meta = "conta " + info.account + " · " + (info.symbols ?? 0) + " posições";
        if (info.arquivo) meta += " · " + info.arquivo;
      } else if (info.arquivo) meta = info.arquivo;
    } else {
      meta = (info && info.error) ? info.error : "indisponível";
    }
    const avisos = (ok && info.avisos && info.avisos.length)
      ? `<div class="avisos">${info.avisos.map(a => "&#9888; " + esc(a)).join("<br>")}</div>` : "";
    return `<div class="src ${ok ? (avisos ? "warn" : "ok") : "bad"}"><span class="pill"></span><div>
      <div class="t">${label}</div><div class="v">${ok ? "OK" : "ERRO"}${info && info.type ? " &middot; " + esc(info.type) : ""}</div>
      <div class="meta" title="${esc(meta)}">${esc(meta)}</div>${avisos}</div></div>`;
  };
  return `<div class="sources">
    ${item("Administrador", s.adm)}
    ${item("Sistema interno", s.system)}
    ${item("Broker", s.broker)}
  </div>`;
}

function kpis(k) {
  if (!k || !k.ccy) return "";
  const cur = k.ccy;
  const diffCls = (v, tol) => v === null || v === undefined ? "" : (Math.abs(v) <= tol ? "ok" : "bad");
  const card = (label, a, b, diff, dec, tol) => {
    const cls = diffCls(diff, tol);
    return `<div class="kpi ${cls}">
      <div class="label">${label}</div>
      <div class="twin"><div><span class="s">ADM</span><div class="n">${fmtN(a, dec)}</div></div>
        <div><span class="s">Sistema</span><div class="n">${fmtN(b, dec)}</div></div></div>
      ${diff !== null && diff !== undefined ? `<div class="diff">&Delta; <b class="${cls === "bad" ? "cell-bad" : ""}">${fmtN(diff, dec)}</b></div>` : ""}
    </div>`;
  };
  let out = card("Cota", k.cota_adm, k.cota_sis, k.diff_cota, 8, 1e-6);
  out += card(`PL (${esc(cur)})`, k.pl_adm, k.pl_sis, k.diff_pl, 2, 1);
  if (k.pl_broker !== null && k.pl_broker !== undefined) {
    out += `<div class="kpi"><div class="label">PL no broker (${esc(cur)})</div>
      <div class="twin"><div><span class="s">NAV do extrato</span><div class="n">${fmtN(k.pl_broker, 2)}</div></div></div>
      <div class="diff muted">ADM &minus; broker: ${fmtN(k.pl_adm - k.pl_broker, 2)}</div></div>`;
  }
  return `<div class="kpis">${out}</div>`;
}

function section(cl, fund) {
  const hasBrk = cl.has_broker;
  const head = `<header>
    <h2>${esc(cl.name)}</h2>
    ${hasBrk ? `<span class="brk">broker: ${esc(cl.broker_label)}</span>` : ""}
    <span class="status-pill ${cl.n_diff === 0 ? "ok" : "bad"}">${cl.n_diff === 0 ? "OK" : cl.n_diff + " divergência(s)"}</span>
    <label class="toggle"><input type="checkbox" ${cl.n_diff > 0 ? "checked" : ""}> só divergências</label>
  </header>`;

  if (!cl.rows.length) return `<div class="section">${head}<div class="empty">sem posições</div></div>`;

  const cur = esc(fund.ccy);
  const th = `<thead><tr>
    <th class="l">Ativo</th><th class="l">ISIN</th>
    <th>Qtd ADM</th><th>Qtd Sistema</th>${hasBrk ? "<th>Qtd Broker</th>" : ""}
    <th class="sep">&Delta; ADM-Sist</th>${hasBrk ? "<th>&Delta; ADM-Brk</th>" : ""}
    <th class="sep">Preço ADM</th><th>Preço Sist</th>
    <th class="sep">Fin ADM (${cur})</th><th>Fin Sist</th><th>&Delta; Fin</th>
    <th class="l sep">Motivo</th>
  </tr></thead>`;

  const bad = (v) => v !== null && v !== undefined && Math.abs(v) > 0.5;
  const rows = cl.rows.map(r => {
    const dCls = (r.status === "bad") ? "cell-bad" : (r.status === "warn" ? "cell-warn" : "");
    const qbrk = hasBrk ? `<td>${r.qty_brk === null ? `<span class="muted">${NADA}</span>` : fmtQ(r.qty_brk)}</td>` : "";
    const dbrk = hasBrk ? `<td class="${bad(r.diff_qty_brk) ? "cell-bad" : ""}">${r.diff_qty_brk === null ? `<span class="muted">${NADA}</span>` : fmtQ(r.diff_qty_brk)}</td>` : "";
    const rowCls = r.status === "bad" ? "isdiff diff" : (r.status === "warn" ? "isdiff warnrow" : "");
    return `<tr class="${rowCls}">
      <td class="l tk">${esc(r.ativo)}</td><td class="l isin">${esc(r.isin || "")}</td>
      <td>${fmtQ(r.qty_adm)}</td><td>${fmtQ(r.qty_sis)}</td>${qbrk}
      <td class="sep ${bad(r.diff_qty_sis) ? "cell-bad" : ""}">${fmtQ(r.diff_qty_sis)}</td>${dbrk}
      <td class="sep">${fmtN(r.price_adm, 2)}</td><td>${fmtN(r.price_sis, 2)}</td>
      <td class="sep">${fmtN(r.value_adm, 0)}</td><td>${fmtN(r.value_sis, 0)}</td>
      <td class="${Math.abs(r.diff_value || 0) > 1 ? dCls : ""}">${fmtN(r.diff_value, 0)}</td>
      <td class="l sep motivo">${esc(r.motivo || "")}</td>
    </tr>`;
  }).join("");

  return `<div class="section">${head}<div class="table-wrap"><table>${th}<tbody>${rows}</tbody></table></div></div>`;
}

function summary(items) {
  const cards = items.map(s => `<div class="scard ${esc(s.status || "info")}">
    <div class="label">${esc(s.label)}</div>
    <div class="vals">
      <div><span class="s">ADM</span>${fmtN(s.adm, 2)}</div>
      <div><span class="s">Sistema</span>${fmtN(s.sistema, 2)}</div>
      ${s.diff !== null && s.diff !== undefined ? `<div><span class="s">&Delta;</span>${fmtN(s.diff, 2)}</div>` : ""}
    </div>
    ${s.note ? `<div class="note">${esc(s.note)}</div>` : ""}
  </div>`).join("");
  return `<h3 class="cls-title">Resumo (caixa, cota offshore)</h3><div class="summary">${cards}</div>`;
}

init();
