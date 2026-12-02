# -*- coding: utf-8 -*-
"""
Relatorio UNICO (dashboard) com abas, consolidando tudo em uma pagina:
  Resumo executivo · Rankings (curto/medio/longo) · Ciclo de vida (padrao grafico)
  · Fatores de valorizacao · Dormentes (comprar antes) · Arbitragem de gradacao
  · Metodologia & impacto de fator.

Reaproveita os renderizadores de fragmento de report.py / lifecycle.py / factors.py
sob uma unica casca (uma CSS, um tema, navegacao por abas).
"""
from __future__ import annotations

import html
import logging
import datetime as dt

import numpy as np
import pandas as pd

from . import config, db, scoring, lifecycle, factors, report

log = logging.getLogger("pokequant.dashboard")

# Custo aproximado de graduar 1 carta na PSA (taxa + envio ida/volta), USD.
GRADING_COST_USD = 25.0


# --------------------------------------------------------------------------- #
def _grading_arb(fdf: pd.DataFrame, top=25) -> pd.DataFrame:
    """Arbitragem de gradacao: cartas onde PSA10 >> raw (comprar raw, graduar,
    vender PSA10). Usa o PSA10 acumulado no banco. Mostra RATIO e spread liquido
    do custo de graduacao. NAO modela a probabilidade de tirar PSA10 (risco)."""
    with db.connect() as conn:
        g = pd.read_sql_query(
            """SELECT g.card_id, g.price AS psa10
                 FROM graded_price_history g
                 JOIN (SELECT card_id, MAX(date) md FROM graded_price_history
                        WHERE grader='PSA' AND grade=10 GROUP BY card_id) m
                   ON g.card_id=m.card_id AND g.date=m.md
                WHERE g.grader='PSA' AND g.grade=10""", conn)
        g9 = pd.read_sql_query(
            """SELECT g.card_id, g.price AS psa9
                 FROM graded_price_history g
                 JOIN (SELECT card_id, MAX(date) md FROM graded_price_history
                        WHERE grader='PSA' AND grade=9 GROUP BY card_id) m
                   ON g.card_id=m.card_id AND g.date=m.md
                WHERE g.grader='PSA' AND g.grade=9""", conn)
    if g.empty:
        return g
    a = fdf.merge(g, on="card_id", how="inner").merge(g9, on="card_id", how="left")
    a = a[(a["price_now"] > 0) & (a["psa10"] > 0)]
    a["ratio"] = a["psa10"] / a["price_now"]
    a["net_spread"] = a["psa10"] - a["price_now"] - GRADING_COST_USD
    # Banda REALISTA de arbitragem: 2.5x-15x. Acima de 15x quase sempre e
    # MISMATCH de impressao (raw de uma versao, PSA10 de outra) ou venda outlier
    # -> excluido para nao vender ilusao. Compravel + liquida.
    a = a[(a["ratio"].between(2.5, 15)) & (a["price_now"].between(4, 400))
          & (a["recent_obs"] >= 4) & (a["net_spread"] > 40)]
    return a.sort_values("ratio", ascending=False).head(top)


def _arb_rows(a: pd.DataFrame) -> str:
    out = []
    for _, r in a.iterrows():
        url = html.escape(str(r.get("url") or "#"))
        psa9 = ("$%d" % r["psa9"]) if pd.notna(r.get("psa9")) else "—"
        yr = int(r["release_year"]) if pd.notna(r.get("release_year")) else "—"
        out.append(f"""<tr>
          <td class="c"><a href="{url}" target="_blank" rel="noopener">{html.escape(str(r['name']))}</a>
            <div class="sub">{html.escape(str(r['set_name']))} · {yr}</div></td>
          <td class="num">${r['price_now']:,.1f}</td>
          <td class="num">{psa9}</td>
          <td class="num"><b>${r['psa10']:,.0f}</b></td>
          <td class="num up"><b>{r['ratio']:.1f}×</b></td>
          <td class="num">${r['net_spread']:,.0f}</td>
        </tr>""")
    return "".join(out)


# --------------------------------------------------------------------------- #
def _mini_list(df, cols, fmt) -> str:
    """Lista compacta p/ o resumo executivo."""
    items = []
    for _, r in df.iterrows():
        items.append("<li>" + fmt(r) + "</li>")
    return "<ul class='mini'>" + "".join(items) + "</ul>"


def _exec_summary(sdf, laneB, by_pattern, disc_modern, arb, val=None, art_df=None,
                  liga_df=None) -> str:
    def money(v):
        return "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"${v:,.0f}"

    long_top = scoring.top_n(sdf, "long", 6)
    long_html = _mini_list(
        long_top, None,
        lambda r: f"<b>{html.escape(str(r['name']))}</b> "
        f"<span class='sub'>{html.escape(str(r.get('set_name') or ''))} · "
        f"{money(r.get('price_now'))}</span>")

    dorm = laneB.head(8) if laneB is not None and not laneB.empty else pd.DataFrame()
    dorm_html = (_mini_list(
        dorm, None,
        lambda r: f"<b>{html.escape(str(r['name']))}</b> "
        f"<span class='sub'>{html.escape(str(r.get('set_name') or ''))} · "
        f"{money(r.get('price_now'))} · DNA {int(r.get('dna_pct',0)*100)}</span>")
        if not dorm.empty else "<p class='desc'>—</p>")

    rec = by_pattern.get("recovery_now", [])[:4]
    rec_html = ("<ul class='mini'>" + "".join(
        f"<li><b>{html.escape(str(_lc_name(m)))}</b> "
        f"<span class='sub'>crash {m['crash']*100:.0f}% · falta {m['upside_to_peak']*100:.0f}% p/ topo</span></li>"
        for m in rec) + "</ul>") if rec else "<p class='desc'>—</p>"

    arb_html = (_mini_list(
        arb.head(6), None,
        lambda r: f"<b>{html.escape(str(r['name']))}</b> "
        f"<span class='sub'>raw {money(r['price_now'])} → PSA10 {money(r['p10'])} · "
        f"P10 {r['P10']*100:.0f}% · EV <span class='up'>{r['ev_ret']*100:+.0f}%</span></span>")
        if arb is not None and not arb.empty else "<p class='desc'>—</p>")

    pos = disc_modern[disc_modern["spearman"] > 0.03].head(4)
    neg = disc_modern[disc_modern["spearman"] < -0.03].head(4)
    fac_html = ("<div class='cols'><div><h4>✅ Puxam p/ cima</h4><ul class='mini'>"
                + "".join(f"<li>{html.escape(r['label'])}</li>" for _, r in pos.iterrows())
                + "</ul></div><div><h4>⛔ Puxam p/ baixo</h4><ul class='mini'>"
                + "".join(f"<li>{html.escape(r['label'])}</li>" for _, r in neg.iterrows())
                + "</ul></div></div>")

    # veredito da validacao (headline): quantas lentes bateram o universo OOS
    val_html = "<p class='desc'>—</p>"
    if val and "error" not in val:
        u_med = val["uni_median"]
        sig = [(nm, st) for nm, st, is_sig in val["strategies"] if is_sig and st["n"]]
        n_beat = sum(1 for _, st in sig if st["med"] > u_med)

        def pv(x):
            return "—" if x is None or np.isnan(x) else f"{(np.exp(x)-1)*100:+.0f}%"
        top = sorted(sig, key=lambda kv: -(kv[1]["med"] if not np.isnan(kv[1]["med"]) else -9))[:3]
        val_html = (
            f"<div class='big {'up' if n_beat >= len(sig)/2 else 'down'}'>"
            f"{n_beat}/{len(sig)} lentes bateram</div>"
            f"<ul class='mini'><li>Universo (benchmark): {pv(u_med)} em 12m</li>"
            + "".join(f"<li>{html.escape(nm.split(' — ')[0].split(' (')[0])}: "
                      f"<b>{pv(st['med'])}</b></li>" for nm, st in top)
            + f"<li>IC do fator DNA: <b>{val['ic']:+.2f}</b></li></ul>")

    # card de ARTE (IR/SIR)
    art_html = "<p class='desc'>—</p>"
    if art_df is not None and not art_df.empty:
        art_html = _mini_list(
            art_df.head(7), None,
            lambda r: f"<b>{html.escape(str(r['name']))}</b>"
            f"{' ★' if r['known_artist'] else ''} "
            f"<span class='sub'>{r['rar_tag']} · {html.escape(str(r['artist']) if pd.notna(r['artist']) else '—')} · "
            f"{money(r['current'])} · caiu {r['max_drop']*100:.0f}%</span>")

    # card de ARBITRAGEM LIGA (BR->CA)
    liga_html = ("<p class='desc'>Sem dados da Liga ainda — rode <code>liga-scan</code> "
                 "na sua máquina (veja a aba Arbitragem Liga→EUA).</p>")
    if liga_df is not None and not liga_df.empty:
        liga_html = _mini_list(
            liga_df.head(6), None,
            lambda r: f"<b>{html.escape(str(r['name']))}</b> "
            f"<span class='sub'>Liga R${r['liga_brl']:,.0f} vs TCG {money(r['tcg_usd'])} · "
            f"<span class='up'>{r['spread']*100:.0f}% + barato</span> · lucro {money(r['profit'])}</span>")

    return f"""
    <div class="cards">
      <div class="ecard wide"><h3>🎨 Arte — IR/SIR (pico→queda→perto do fundo)</h3>{art_html}
        <div class="tiny">★ = artista conhecido. Tese de mercado de arte. Veja a aba Arte p/ filtrar IR/SIR.</div></div>
      <div class="ecard wide"><h3>🌎 Arbitragem Liga (BR) → Califórnia</h3>{liga_html}
        <div class="tiny">Comprar ING+NM na Liga ≥30% + barato que o TCGplayer e revender na CA (deságio ~20%).</div></div>
      <div class="ecard"><h3>🪤 Dormentes — comprar antes (recentes, líquidas)</h3>{dorm_html}
        <div class="tiny">DNA de vencedora + preço parado. A ideia mais acionável.</div></div>
      <div class="ecard"><h3>💰 Arbitragem de gradação (EV líq. sobre capital)</h3>{arb_html}
        <div class="tiny">Comprar raw, graduar (~${GRADING_COST_USD:.0f}), vender graded. EV pondera P(nota).</div></div>
      <div class="ecard"><h3>✅ O sinal funciona? (validação fora-da-amostra)</h3>{val_html}
        <div class="tiny">Testado só com dados até 12m atrás; retorno medido depois.</div></div>
      <div class="ecard"><h3>🏛️ Núcleo longo prazo (5 anos)</h3>{long_html}
        <div class="tiny">Escassez + retorno de longo prazo. Comprar e guardar.</div></div>
      <div class="ecard"><h3>🔁 Virando agora (fundo confirmado)</h3>{rec_html}</div>
      <div class="ecard wide"><h3>📈 O que move o mercado (modernas)</h3>{fac_html}</div>
    </div>"""


def _lc_name(m):
    return m.get("_name", m.get("card_id"))


# --------------------------------------------------------------------------- #
def _lifecycle_tab(by_pattern, series, meta) -> str:
    blocks = []
    for pat, title, desc in lifecycle.SECTIONS:
        items = by_pattern.get(pat, [])[:8]
        cards = "".join(
            lifecycle._card_block(it["card_id"], *series[it["card_id"]], it, meta)
            for it in items if it["card_id"] in series)
        blocks.append(f"<h3>{title}</h3><p class='desc'>{desc}</p>"
                      f"<div class='lcgrid'>{cards or '<p class=desc>—</p>'}</div>")
    return "".join(blocks)


def _rankings_tab(sdf, series) -> str:
    out = []
    for h in ("long", "medium", "short"):
        out.append(f"<h3>{report.HORIZON_TITLE[h]}</h3>"
                   f"<p class='desc'>{report.HORIZON_DESC[h]}</p>"
                   + report._table(sdf, h, series, config.TOP_N_PER_HORIZON))
    return "".join(out)


def _factors_tab(fdf, disc_all, disc_modern, opp) -> str:
    return f"""
    <h3>🏆 Perfil vencedor</h3>{factors._profile_bullets(disc_all)}
    <h3 style="margin-top:16px">Fatores lado a lado</h3>
    <div class="tabs2"><div><h4>Universo todo ({len(fdf):,})</h4>{factors._factor_table(disc_all)}</div>
    <div><h4>Modernas 2020+</h4>{factors._factor_table(disc_modern)}</div></div>
    <h3 style="margin-top:18px">Oportunidades recentes (momentum — já subindo)</h3>
    <p class="desc">⚠️ Enviesada por momentum. Para entrada antecipada use a aba Dormentes.</p>
    <table><thead><tr><th>Carta</th><th>Ano</th><th>Preço</th><th>PSA10</th>
      <th>Liq</th><th>12m</th><th>24m</th><th>Longo</th><th>Fatores</th></tr></thead>
      <tbody>{factors._opp_rows(opp)}</tbody></table>"""


def _total_line(df, col="price_now") -> str:
    """Linha de capital total (soma dos precos raw) da lista."""
    if df is None or df.empty or col not in df:
        return ""
    t = float(pd.to_numeric(df[col], errors="coerce").fillna(0).sum())
    return (f'<div class="tottot">💰 Capital para comprar tudo: <b>${t:,.0f}</b> '
            f'(R${t*config.USD_BRL:,.0f}) · {len(df)} cartas</div>')


def _dormant_tab(laneA, laneB) -> str:
    a = (f"""{_total_line(laneA)}<table><thead><tr><th>Carta</th><th>Ano</th><th>Fase</th><th>Preço</th>
      <th>PSA10</th><th>Crash</th><th>Abaixo topo</th><th>Falta topo</th><th>6m</th>
      <th>Longo</th><th>DNA</th><th>Fatores</th></tr></thead>
      <tbody>{factors._dormant_A_rows(laneA)}</tbody></table>"""
         if laneA is not None and not laneA.empty else "<p class='desc'>—</p>")
    b = (f"""{_total_line(laneB)}<table><thead><tr><th>Carta</th><th>Ano</th><th>Preço</th><th>PSA10</th>
      <th>DNA</th><th>Queda máx</th><th>6m</th><th>12m</th><th>Longo</th>
      <th>Fatores</th></tr></thead>
      <tbody>{factors._dormant_B_rows(laneB)}</tbody></table>"""
         if laneB is not None and not laneB.empty else "<p class='desc'>—</p>")
    return f"""
    <p class="desc"><b>A ideia central:</b> DNA de vencedora + preço que ainda NÃO se moveu
    + fase de acumulação do gráfico. O inverso de correr atrás do que já subiu.</p>
    <h3>Lane B — RECENTES 2023+ (alvo: líquidas, fáceis de achar)</h3>{b}
    <h3 style="margin-top:16px">Lane A — clássicos que ficaram baratos (base formada)</h3>{a}"""


# --------------------------------------------------------------------------- #
def generate(sdf, out_path=None) -> str:
    """Computa lifecycle + fatores e renderiza a pagina unica com abas."""
    run_dt = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    with db.connect() as conn:
        counts = db.counts(conn)

    # séries p/ sparklines dos rankings
    from .scoring import top_n
    top_ids = set()
    for h in ("long", "medium", "short"):
        top_ids.update(top_n(sdf, h, config.TOP_N_PER_HORIZON)["card_id"].astype(int))
    rank_series = report._load_series(sorted(top_ids))

    # lifecycle
    try:
        lc_series, lc_meta = lifecycle._load_series()
        lc_hits = lifecycle.scan(lc_series)
        by_pattern = {}
        for hh in lc_hits:
            hh["_name"] = str(lc_meta.loc[hh["card_id"], "name"]) \
                if hh["card_id"] in lc_meta.index else str(hh["card_id"])
            by_pattern.setdefault(hh["pattern"], []).append(hh)
        for k in by_pattern:
            by_pattern[k].sort(key=lambda x: x["score"], reverse=True)
    except Exception as exc:                       # noqa: BLE001
        log.warning("lifecycle no dashboard falhou: %s", exc)
        lc_series, lc_meta, by_pattern = {}, pd.DataFrame(), {}

    # fatores + telas
    fdf = factors.add_pred_apprec(factors.build_factor_frame())
    disc_all = factors.discover(fdf)
    disc_modern = factors.discover(fdf[fdf["release_year"] >= 2020])
    opp = factors.screen_recent(fdf, top_n=25)
    laneA, laneB = factors.screen_dormant(fdf)
    factors._enrich_psa10([opp, laneA, laneB])

    # Arbitragem de gradacao com EV (P(nota) da mistura de vendas eBay)
    from . import grading, validate
    arb = grading.grading_ev(fdf)

    # Validacao walk-forward (fora-da-amostra) - pode ser lenta; nao derruba o resto
    try:
        val = validate.run_validation()
    except Exception as exc:                       # noqa: BLE001
        log.warning("validacao no dashboard falhou: %s", exc)
        val = {"error": str(exc)}

    # Arte: IR/SIR com padrao pico->queda->fundo + artista
    from . import art
    try:
        art.ensure_artist_data()                   # cacheado; so busca faltantes
        art_cat, art_series = art.load_universe()
        art_df = art.rank(top=40)
    except Exception as exc:                        # noqa: BLE001
        log.warning("arte no dashboard falhou: %s", exc)
        art_df, art_series = pd.DataFrame(), {}

    # Arbitragem Liga (BR) -> California (le do cache liga_prices; opt-in via liga-scan)
    from . import arbliga
    try:
        liga_df = arbliga.compute(fdf)
    except Exception as exc:                        # noqa: BLE001
        log.warning("arbitragem liga no dashboard falhou: %s", exc)
        liga_df = pd.DataFrame()
    liga_html = arbliga.render_section(liga_df)

    exec_html = _exec_summary(sdf, laneB, by_pattern, disc_modern, arb, val, art_df, liga_df)
    rankings_html = _rankings_tab(sdf, rank_series)
    lifecycle_html = _lifecycle_tab(by_pattern, lc_series, lc_meta)
    factors_html = _factors_tab(fdf, disc_all, disc_modern, opp)
    dormant_html = _dormant_tab(laneA, laneB)
    arb_html = grading.render_section(arb)
    val_html = validate.render_section(val)
    art_html = art.render_section(art_df, art_series)

    meth_html = f"""
    <h3>Pesos do modelo por horizonte (editáveis em config.py)</h3>
    {report._weights_table()}
    <p class="desc">Cada fator é winsorizado + z-score; o score é a soma ponderada.
    <b>Mercado ilíquido → janelas longas (12m/24m/período-cheio) pesam mais que 3m/6m.</b>
    Nos rankings, cada carta mostra os fatores que mais pesaram (coluna "Principais fatores")
    = o impacto de cada fator de decisão.</p>
    <h3 style="margin-top:16px">Cobertura e limites</h3>
    <ul class="desc">
      <li>Preço = mercado <b>raw</b> TCGplayer (sem PSA), cobertura total (~{counts['cards']:,} cartas).</li>
      <li>Histórico desde <b>fev/2024</b> (~2,4 anos); +3 anos exige fonte paga (PriceCharting US$49, fora do orçamento).</li>
      <li>PSA10 = referência de valor (não filtro); graded só nas cartas priorizadas.</li>
      <li>Validação walk-forward na aba própria (teste fora-da-amostra do sinal);
          custo de transação já entra na aba de arbitragem, ainda não nos rankings.</li>
    </ul>"""

    cost = 9.99 if config.ENABLE_PPT else 0.0
    doc = _shell(run_dt, counts, cost, exec_html, art_html, liga_html, dormant_html,
                 arb_html, val_html, rankings_html, lifecycle_html, factors_html, meth_html)

    # UM arquivo que voce abre: index.html (o servidor da porta 8080 serve ele).
    out_path = out_path or (config.REPORT_DIR / "index.html")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    # Snapshot datado (p/ comparar semana a semana) numa subpasta, fora do caminho.
    hist = config.REPORT_DIR / "history"
    hist.mkdir(exist_ok=True)
    with open(hist / f"dashboard_{dt.date.today().isoformat()}.html",
              "w", encoding="utf-8") as fh:
        fh.write(doc)
    log.info("Dashboard salvo: %s (historico em reports/history/)", out_path)
    return str(out_path)


def _shell(run_dt, counts, cost, *panes) -> str:
    (exec_html, art_html, liga_html, dormant_html, arb_html, val_html, rankings_html,
     lifecycle_html, factors_html, meth_html) = panes
    brl = f"R${cost*config.USD_BRL:,.2f}"
    tabs = [("resumo", "🎯 Resumo", exec_html),
            ("arte", "🎨 Arte (IR/SIR)", art_html),
            ("liga", "🌎 Arbitragem Liga→EUA", liga_html),
            ("dormentes", "🪤 Dormentes", dormant_html),
            ("arb", "💰 Arbitragem EV", arb_html),
            ("validacao", "✅ Validação", val_html),
            ("rankings", "📊 Rankings", rankings_html),
            ("ciclo", "🔁 Ciclo de vida", lifecycle_html),
            ("fatores", "📈 Fatores", factors_html),
            ("metodo", "🧮 Metodologia", meth_html)]
    btns = "".join(
        f'<button class="tabbtn{" active" if i == 0 else ""}" data-tab="{tid}">{lbl}</button>'
        for i, (tid, lbl, _) in enumerate(tabs))
    panes_html = "".join(
        f'<div id="{tid}" class="tabpane{" active" if i == 0 else ""}">{content}</div>'
        for i, (tid, _, content) in enumerate(tabs))
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pokémon TCG — Dashboard Quant — {run_dt}</title>
<style>
{_CSS}
</style></head><body><div class="wrap">
<header>
  <h1>🃏 Pokémon TCG — Dashboard Quantitativo</h1>
  <div class="byline">Gerado em {run_dt} · {counts['cards']:,} cartas · {counts['sets']:,} coleções
    · {counts['price_history']:,} pontos · custo {brl}/mês · US$1=R${config.USD_BRL:.2f}</div>
</header>
<div class="tabbar">{btns}</div>
{panes_html}
<footer>PokemonTCG_Quant · relatório único · descritivo, não é recomendação · uso pessoal.</footer>
</div>
<script>
document.querySelectorAll('.tabbtn').forEach(function(b){{
  b.addEventListener('click', function(){{
    document.querySelectorAll('.tabbtn').forEach(x=>x.classList.remove('active'));
    document.querySelectorAll('.tabpane').forEach(x=>x.classList.remove('active'));
    b.classList.add('active');
    document.getElementById(b.dataset.tab).classList.add('active');
    window.scrollTo(0,0);
  }});
}});
</script>
</body></html>"""


_CSS = """
:root{--bg:#0f1419;--panel:#171d26;--line:#26303d;--fg:#e6edf3;--muted:#8b98a5;
  --accent:#f5c518;--up:#2ec26a;--down:#e5534b;--chip:#1f2733;}
@media(prefers-color-scheme:light){:root{--bg:#f6f7f9;--panel:#fff;--line:#e3e7ed;
  --fg:#1a2230;--muted:#5b6673;--accent:#c99700;--chip:#eef1f5;}}
:root[data-theme="dark"]{--bg:#0f1419;--panel:#171d26;--line:#26303d;--fg:#e6edf3;--muted:#8b98a5;--chip:#1f2733;}
:root[data-theme="light"]{--bg:#f6f7f9;--panel:#fff;--line:#e3e7ed;--fg:#1a2230;--muted:#5b6673;--chip:#eef1f5;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 -apple-system,Segoe UI,Roboto,Arial,sans-serif}
.wrap{max-width:1200px;margin:0 auto;padding:20px 16px 80px}
h1{font-size:23px;margin:0 0 4px}h3{font-size:16px;margin:14px 0 4px}h4{margin:6px 0}
.byline{color:var(--muted);font-size:12.5px}
.tabbar{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:6px;
  background:var(--bg);padding:12px 0;margin:8px 0 4px;border-bottom:1px solid var(--line)}
.tabbtn{background:var(--chip);border:1px solid var(--line);border-radius:20px;
  padding:6px 13px;font-size:13px;color:var(--fg);cursor:pointer}
.tabbtn.active{background:var(--accent);color:#111;border-color:var(--accent);font-weight:600}
.tabpane{display:none;background:var(--panel);border:1px solid var(--line);
  border-radius:12px;padding:16px;margin-top:10px;overflow-x:auto}
.tabpane.active{display:block}
.desc{color:var(--muted);font-size:12.5px;margin:0 0 10px}
ul.desc{padding-left:18px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid var(--line);white-space:nowrap;vertical-align:top}
th{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.03em}
.num{text-align:right;font-variant-numeric:tabular-nums}
td.card,td.c{white-space:normal;min-width:170px}
td.card a,td.c a{color:var(--fg);font-weight:600;text-decoration:none}
td.card a:hover,td.c a:hover{color:var(--accent)}
.sub{color:var(--muted);font-size:11px}
.rank{color:var(--accent);font-weight:700}
.why{white-space:normal;color:var(--muted);font-size:11.5px;min-width:150px}
.conf{position:relative}
.conf .bar{display:inline-block;height:5px;width:34px;border-radius:3px;margin-right:6px;vertical-align:middle;
  background:linear-gradient(90deg,var(--accent) calc(var(--v)*100%),var(--line) 0)}
.spark{display:block}
.up{color:var(--up);font-weight:600}.down{color:var(--down);font-weight:600}.mut,.muted{color:var(--muted)}
.chip{display:inline-block;background:var(--chip);border:1px solid var(--line);border-radius:20px;
  padding:1px 8px;font-size:10.5px;margin:1px 3px 1px 0}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:16px}.cols ul{margin:4px 0;padding-left:18px}
.tabs2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.ecard{border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:var(--bg)}
.ecard.wide{grid-column:1/-1}
.ecard h3{margin:0 0 6px;font-size:14px}
ul.mini{margin:2px 0;padding-left:16px}ul.mini li{font-size:12.5px;margin:3px 0}
.tiny{color:var(--muted);font-size:11px;margin-top:6px;border-top:1px dashed var(--line);padding-top:5px}
.lcgrid{display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(300px,1fr))}
.lc{border:1px solid var(--line);border-radius:10px;padding:11px;background:var(--bg)}
.lc-h a{color:var(--fg);font-weight:700;text-decoration:none;font-size:14px}
.lc-h a:hover{color:var(--accent)}
.lc-set{display:block;color:var(--muted);font-size:11px;margin:2px 0}
.lc-head{font-size:12px;margin:4px 0 6px}
.chart{display:block;background:transparent}
.lc-m{display:flex;gap:10px;flex-wrap:wrap;margin-top:8px}
.lc-m span{display:flex;flex-direction:column;font-variant-numeric:tabular-nums}
.lc-m b{font-size:13px}.lc-m i{color:var(--muted);font-size:10px;font-style:normal}
table.weights td:first-child{white-space:normal}
.big{font-size:26px;font-weight:700;margin:2px 0}
.artfilter{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0 12px}
.afbtn{background:var(--chip);border:1px solid var(--line);border-radius:20px;
  padding:5px 12px;font-size:12.5px;color:var(--fg);cursor:pointer}
.afbtn.active{background:var(--accent);color:#111;border-color:var(--accent);font-weight:600}
.arttotal,.tottot{background:var(--chip);border:1px solid var(--line);border-radius:8px;
  padding:8px 12px;margin:6px 0 12px;font-size:13px}
.arttotal .mut,.tottot .mut{font-size:11px}
pre.code{background:var(--chip);border:1px solid var(--line);border-radius:8px;
  padding:10px 12px;font-size:12px;overflow-x:auto;white-space:pre;color:var(--fg)}
.decwrap{display:flex;flex-direction:column;gap:3px;max-width:520px}
.decrow{display:flex;align-items:center;gap:8px;font-size:12px}
.decn{width:28px;color:var(--muted);font-variant-numeric:tabular-nums}
.decbar{height:12px;border-radius:3px;min-width:2px}
.decv{font-variant-numeric:tabular-nums}
@media(max-width:820px){.cols,.tabs2,.cards{grid-template-columns:1fr}}
footer{color:var(--muted);font-size:11.5px;margin-top:26px;text-align:center}
"""
