# -*- coding: utf-8 -*-
"""Gera o relatorio HTML self-contained (CSS/SVG inline, tema claro/escuro)."""
from __future__ import annotations

import json
import html
import logging
import datetime as dt

import numpy as np
import pandas as pd

from . import config, db

log = logging.getLogger("pokequant.report")

FACTOR_LABELS = {
    "mom_1m": "Momentum 1m", "mom_3m": "Momentum 3m", "mom_6m": "Momentum 6m",
    "mom_12m": "Momentum 12m", "mom_24m": "Momentum 24m",
    "mom_full": "Retorno período cheio (máx)", "trend_slope": "Tendencia (inclinacao)",
    "trend_r2": "Tendencia (R2)", "vol_penalty": "Baixa volatilidade",
    "drawdown_penalty": "Perto do topo", "scarcity": "Escassez",
    "vintage": "Premio vintage", "rarity": "Raridade", "chase": "IP/Personagem",
    "liquidity": "Liquidez", "grade_premium": "Premio PSA10/raw",
    "grade_spread": "Spread PSA10/9", "pop_scarcity": "Escassez (pop PSA)",
}
HORIZON_TITLE = {
    "long": "Longo Prazo (5 anos) — tese principal",
    "medium": "Medio Prazo (6–18 meses)",
    "short": "Curto Prazo (1–3 meses)",
}
HORIZON_DESC = {
    "long": "Peso em escassez estrutural, era vintage, raridade e forca de IP. "
            "Cartas para comprar e guardar.",
    "medium": "Equilibrio entre momentum, limpeza do regime de tendencia, "
              "liquidez e escassez.",
    "short": "Momentum recente + regime de tendencia + liquidez. Sinais taticos, "
             "maior giro e risco.",
}


def _fmt_usd(v) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"${v:,.2f}"


def _fmt_brl(v) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"R${v*config.USD_BRL:,.2f}"


def _load_series(card_ids: list[int]) -> dict[int, list[tuple[str, float]]]:
    if not card_ids:
        return {}
    with db.connect() as conn:
        q = f"""SELECT card_id, date, COALESCE(market,mid,low) AS price
                  FROM price_history
                 WHERE source='tcgplayer'
                   AND card_id IN ({','.join('?'*len(card_ids))})
                 ORDER BY date"""
        rows = conn.execute(q, card_ids).fetchall()
    out: dict[int, list] = {}
    for r in rows:
        if r["price"]:
            out.setdefault(r["card_id"], []).append((r["date"], float(r["price"])))
    return out


def _sparkline(series: list[tuple[str, float]], w=140, h=34) -> str:
    if not series or len(series) < 2:
        return '<span class="muted">—</span>'
    ys = [p for _, p in series]
    lo, hi = min(ys), max(ys)
    rng = (hi - lo) or 1.0
    n = len(ys)
    pts = []
    for i, y in enumerate(ys):
        x = i / (n - 1) * (w - 4) + 2
        yy = h - 2 - (y - lo) / rng * (h - 4)
        pts.append(f"{x:.1f},{yy:.1f}")
    up = ys[-1] >= ys[0]
    color = "var(--up)" if up else "var(--down)"
    return (f'<svg class="spark" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<polyline fill="none" stroke="{color}" stroke-width="1.5" '
            f'points="{" ".join(pts)}"/></svg>')


def _rationale(row: pd.Series, horizon: str) -> str:
    try:
        sub = json.loads(row[f"subscores_{horizon}"])
    except (ValueError, KeyError, TypeError):
        sub = {}
    parts = []
    for k, v in sub.items():
        lbl = FACTOR_LABELS.get(k, k)
        sign = "+" if v >= 0 else "−"
        parts.append(f"{lbl} ({sign})")
    return ", ".join(parts) if parts else "—"


def _coverage(df: pd.DataFrame) -> dict:
    return {
        "graded": bool(df["grade_premium"].notna().any()),
        "population": bool(df["pop_scarcity"].notna().any()),
        "liquidity_real": bool(df["liquidity_real"].notna().any()),
    }


def _table(df: pd.DataFrame, horizon: str, series: dict, n: int) -> str:
    from .scoring import top_n
    sel = top_n(df, horizon, n)
    rows_html = []
    for _, r in sel.iterrows():
        cid = int(r["card_id"])
        name = html.escape(str(r["name"]))
        setn = html.escape(str(r.get("set_name") or ""))
        rar = html.escape(str(r.get("rarity") or "—"))
        era = html.escape(str(r.get("era") or "—"))
        yr = r.get("release_year")
        yr = int(yr) if pd.notna(yr) else "—"
        price = r.get("price_now")
        url = html.escape(str(r.get("url") or "#"))
        conf = r.get("confidence", 0)
        m12 = r.get("mom_12m"); m24 = r.get("mom_24m"); mfull = r.get("mom_full")
        span_y = (r.get("span_months") or 0) / 12.0
        def pct(x):
            return "—" if x is None or (isinstance(x, float) and np.isnan(x)) \
                else f'{(np.exp(x)-1)*100:+.0f}%'
        long_cell = (f'{pct(mfull)}<div class="sub">{span_y:.1f}a</div>'
                     if mfull is not None and not (isinstance(mfull, float) and np.isnan(mfull))
                     else "—")
        rows_html.append(f"""
      <tr>
        <td class="rank">{int(r[f'rank_{horizon}'])}</td>
        <td class="card">
          <a href="{url}" target="_blank" rel="noopener">{name}</a>
          <div class="sub">{setn} · #{html.escape(str(r.get('number') or ''))}</div>
        </td>
        <td>{rar}</td>
        <td>{era}<div class="sub">{yr}</div></td>
        <td class="num">{_fmt_usd(price)}<div class="sub">{_fmt_brl(price)}</div></td>
        <td class="num">{pct(m12)}</td>
        <td class="num">{pct(m24)}</td>
        <td class="num">{long_cell}</td>
        <td>{_sparkline(series.get(cid, []))}</td>
        <td class="conf"><span class="bar" style="--v:{conf}"></span>{conf:.2f}</td>
        <td class="why">{_rationale(r, horizon)}</td>
      </tr>""")
    return f"""
    <table>
      <thead><tr>
        <th>#</th><th>Carta</th><th>Raridade</th><th>Era</th>
        <th>Preco</th><th>12m</th><th>24m</th><th>Longo (máx)</th><th>Histórico</th>
        <th>Conf.</th><th>Principais fatores</th>
      </tr></thead>
      <tbody>{''.join(rows_html)}</tbody>
    </table>"""


def _weights_table() -> str:
    hs = ["long", "medium", "short"]
    factors = sorted({f for w in config.SCORING_WEIGHTS.values() for f in w})
    rows = []
    for f in factors:
        cells = "".join(
            f"<td class='num'>{config.SCORING_WEIGHTS[h].get(f,'')}</td>" for h in hs)
        rows.append(f"<tr><td>{FACTOR_LABELS.get(f,f)}</td>{cells}</tr>")
    return f"""
    <table class="weights">
      <thead><tr><th>Fator</th><th>Longo</th><th>Medio</th><th>Curto</th></tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>"""


def generate(df: pd.DataFrame, out_path=None) -> str:
    run_dt = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    cov = _coverage(df)
    with db.connect() as conn:
        c = db.counts(conn)

    # Series so das cartas que aparecem em alguma tabela.
    from .scoring import top_n
    top_ids = set()
    for h in ("long", "medium", "short"):
        top_ids.update(top_n(df, h, config.TOP_N_PER_HORIZON)["card_id"].astype(int))
    series = _load_series(sorted(top_ids))

    sources = ["tcgcsv.com (grátis)"]
    if config.ENABLE_POKEMONTCG_IO:
        sources.append("pokemontcg.io (grátis)")
    if config.ENABLE_PPT:
        sources.append("PokemonPriceTracker (US$9,99/mês)")
    if config.ENABLE_PSA_POPULATION:
        sources.append("PSA pop via Apify (opt-in)")
    cost = 9.99 if config.ENABLE_PPT else 0.0

    def flag(b):
        return ('<span class="ok">sim</span>' if b
                else '<span class="no">não</span>')

    sections = []
    for h in ("long", "medium", "short"):
        sections.append(f"""
    <section>
      <h2>{HORIZON_TITLE[h]}</h2>
      <p class="hdesc">{HORIZON_DESC[h]}</p>
      {_table(df, h, series, config.TOP_N_PER_HORIZON)}
    </section>""")

    doc = f"""<!doctype html>
<html lang="pt-BR"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PokemonTCG Quant — {run_dt}</title>
<style>
:root {{
  --bg:#0f1419; --panel:#171d26; --line:#26303d; --fg:#e6edf3; --muted:#8b98a5;
  --accent:#f5c518; --up:#2ec26a; --down:#e5534b; --chip:#1f2733;
}}
@media (prefers-color-scheme: light) {{
  :root {{ --bg:#f6f7f9; --panel:#fff; --line:#e3e7ed; --fg:#1a2230;
           --muted:#5b6673; --accent:#c99700; --chip:#eef1f5; }}
}}
:root[data-theme="dark"]{{--bg:#0f1419;--panel:#171d26;--line:#26303d;--fg:#e6edf3;--muted:#8b98a5;--chip:#1f2733;}}
:root[data-theme="light"]{{--bg:#f6f7f9;--panel:#fff;--line:#e3e7ed;--fg:#1a2230;--muted:#5b6673;--chip:#eef1f5;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--fg);
  font:14px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;}}
.wrap{{max-width:1180px;margin:0 auto;padding:24px 18px 80px}}
header h1{{margin:0 0 4px;font-size:26px;letter-spacing:-.02em}}
.byline{{color:var(--muted);font-size:13px}}
.nav{{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 0}}
.nav a{{background:var(--chip);border:1px solid var(--line);border-radius:20px;
  padding:5px 12px;font-size:12.5px;color:var(--fg);text-decoration:none}}
.nav a:hover{{border-color:var(--accent);color:var(--accent)}}
.disclaimer{{background:var(--chip);border:1px solid var(--line);
  border-left:3px solid var(--accent);border-radius:8px;padding:12px 14px;
  margin:18px 0;color:var(--muted);font-size:12.5px}}
.grid{{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));
  margin:18px 0}}
.stat{{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}}
.stat .k{{color:var(--muted);font-size:12px}}
.stat .v{{font-size:20px;font-weight:600;margin-top:2px}}
section{{background:var(--panel);border:1px solid var(--line);border-radius:12px;
  padding:18px;margin:18px 0}}
h2{{font-size:18px;margin:0 0 4px}}
.hdesc{{color:var(--muted);margin:0 0 14px;font-size:13px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
.wrap>section{{overflow-x:auto}}
th,td{{text-align:left;padding:8px 9px;border-bottom:1px solid var(--line);
  vertical-align:top;white-space:nowrap}}
th{{color:var(--muted);font-weight:600;font-size:11.5px;text-transform:uppercase;
  letter-spacing:.03em}}
td.card{{white-space:normal;min-width:180px}}
td.card a{{color:var(--fg);text-decoration:none;font-weight:600}}
td.card a:hover{{color:var(--accent)}}
.sub{{color:var(--muted);font-size:11px;margin-top:1px}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}
.rank{{color:var(--accent);font-weight:700}}
.why{{white-space:normal;color:var(--muted);font-size:11.5px;min-width:170px}}
.conf{{position:relative}}
.conf .bar{{display:inline-block;height:5px;width:38px;border-radius:3px;
  background:linear-gradient(90deg,var(--accent) calc(var(--v)*100%),var(--line) 0);
  margin-right:6px;vertical-align:middle}}
.spark{{display:block}}
.ok{{color:var(--up);font-weight:600}} .no{{color:var(--down)}}
.muted{{color:var(--muted)}}
details{{margin:8px 0}} summary{{cursor:pointer;color:var(--accent);font-weight:600}}
table.weights td:first-child{{white-space:normal}}
footer{{color:var(--muted);font-size:11.5px;margin-top:30px;text-align:center}}
</style></head>
<body><div class="wrap">
<header>
  <h1>🃏 Pokémon TCG — Painel Quantitativo</h1>
  <div class="byline">Gerado em {run_dt} · Modelo de fatores multi-horizonte ·
    Câmbio exibição: US$1 = R${config.USD_BRL:.2f}</div>
  <nav class="nav">
    <a href="index.html">📊 Painel principal</a>
    <a href="lifecycle.html">🔁 Ciclo de vida (padrão gráfico)</a>
    <a href="factors.html">📈 Fatores + oportunidades dormentes</a>
  </nav>
</header>

<div class="disclaimer">
  <b>Aviso.</b> Isto é um <b>ranking de fatores</b>, não previsão de preço nem
  recomendação de investimento. Colecionáveis são ativos ilíquidos, voláteis e
  sujeitos a fraude/reimpressão. O score mede potencial <i>relativo</i> na amostra
  segundo os pesos configurados (editáveis em <code>config.py</code>). Faça sua
  própria diligência. Preços = mercado raw TCGplayer (USD), atraso de até ~24h.
  Histórico desde fev/2024 (~2,4 anos); por ser mercado ilíquido, as colunas
  priorizam 12m / 24m / período-cheio (janelas curtas = ruído).
</div>

<div class="grid">
  <div class="stat"><div class="k">Universo analisado</div>
    <div class="v">{len(df):,}</div><div class="sub">de {c['cards']:,} cartas no catálogo</div></div>
  <div class="stat"><div class="k">Coleções</div><div class="v">{c['sets']:,}</div></div>
  <div class="stat"><div class="k">Pontos de preço</div>
    <div class="v">{c['price_history']:,}</div></div>
  <div class="stat"><div class="k">Custo/mês</div>
    <div class="v">{_fmt_brl(cost)}</div><div class="sub">{_fmt_usd(cost)}</div></div>
</div>

<div class="grid">
  <div class="stat"><div class="k">Preços graded (PSA)</div><div class="v">{flag(cov['graded'])}</div></div>
  <div class="stat"><div class="k">População PSA</div><div class="v">{flag(cov['population'])}</div></div>
  <div class="stat"><div class="k">Liquidez real (eBay)</div><div class="v">{flag(cov['liquidity_real'])}</div></div>
  <div class="stat"><div class="k">Fontes ativas</div>
    <div class="v" style="font-size:13px;font-weight:500">{html.escape(' · '.join(sources))}</div></div>
</div>

{''.join(sections)}

<section>
  <h2>Metodologia (auditável)</h2>
  <details open><summary>Pesos do modelo por horizonte</summary>
  {_weights_table()}
  <p class="muted" style="font-size:12px">Cada fator é winsorizado (percentis
  {int(config.WINSOR_LIMITS[0]*100)}–{int(config.WINSOR_LIMITS[1]*100)}) e
  convertido em z-score na amostra; o score é a soma ponderada. Fator ausente
  conta como 0 (neutro). "Conf." = profundidade da série + presença de dados
  graded/liquidez.</p></details>
  <details><summary>O que o modelo <b>não</b> cobre neste tier</summary>
  <ul class="muted" style="font-size:12.5px">
    <li>População PSA real e preços graded exigem tier pago/opt-in — quando
        ausentes, a escassez usa proxies (idade/tamanho do set, raridade, IP).</li>
    <li>Histórico do backbone gratuito começa em fev/2024 (arquivo tcgcsv).</li>
    <li>Sem dados de vendas fechadas do eBay no tier grátis (liquidez = proxy).</li>
    <li>Não modela reimpressões futuras, mudanças de regra competitiva nem fraude.</li>
  </ul></details>
</section>

<footer>PokemonTCG_Quant v{__import__('pokequant').__version__} ·
  dados: tcgcsv/TCGplayer · uso pessoal, não redistribuir.</footer>
</div>
<script>
// respeita toggle de tema se o host injetar data-theme; senao usa prefers.
</script>
</body></html>"""

    out_path = out_path or (config.REPORT_DIR /
                            f"pokemon_quant_{dt.date.today().isoformat()}.html")
    out_path = str(out_path)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    # copia "latest" e "index" (index = raiz do servidor local de preview)
    for alias in ("latest.html", "index.html"):
        with open(config.REPORT_DIR / alias, "w", encoding="utf-8") as fh:
            fh.write(doc)
    log.info("Relatorio salvo: %s", out_path)
    return out_path
