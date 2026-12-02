# -*- coding: utf-8 -*-
"""
Detector do padrao "ciclo de vida" da carta:

    pico de lancamento  ->  crash (oferta inunda, hype passa)
                        ->  estagnacao  ->  recuperacao (as vezes superando o topo)

Para cada carta, sobre a serie de preco, mede:
  early_peak      pico na primeira parte da janela (o "topo" de referencia)
  trough          fundo apos o pico
  crash           queda pico->fundo (%)
  rec_from_trough recuperacao fundo->atual (%)
  cur_vs_peak     atual vs topo (>0 = superou o topo)
  slope           inclinacao (log) da perna recente (forca da recuperacao)
  upside_to_peak  quanto falta para reencostar no topo (alvo de recuperacao)

Classifica em:
  recovery_now     pico -> crash -> (estagnou) -> subindo agora, ainda ABAIXO do topo
                   => possivel ENTRADA (upside ate reencostar/superar o topo)
  completed        crashou e depois SUPEROU o topo dentro da nossa janela (V completo)
  crashed_stagnant crashou e ainda nao virou (watchlist)

RESSALVA DE DADOS: historico gratis comeca em fev/2024. Um ciclo completo leva anos;
o pico ORIGINAL de cartas vintage foi nos anos 90/2000, fora da janela. Entao aqui o
"early_peak" e o pico DENTRO da nossa janela, e o padrao mais confiavel de detectar e
crash->estagnacao->recuperacao (2024-2026), que e o ponto de entrada de interesse.
"""
from __future__ import annotations

import re
import html
import logging
import datetime as dt

import numpy as np
import pandas as pd

from . import config, db

log = logging.getLogger("pokequant.lifecycle")

MIN_OBS = 16              # precisa de serie longa p/ ter "forma"
CRASH_MIN = 0.30         # crash minimo p/ contar como ciclo (30%)
CRASH_MAX = 0.95         # acima disso quase sempre e glitch de preco
REC_FROM_TROUGH_MIN = 0.10
MIN_PRICE = 15.0         # piso do preco ATUAL (cartas de valor real)
PEAK_FLOOR = 15.0        # o topo tem que ter sido um preco de verdade
TROUGH_FLOOR = 3.0       # fundo abaixo disso costuma ser print ruim
REC_CURRENT_MIN_FRAC = 0.30   # p/ "recovery_now": atual >= 30% do topo

# "Sets"/raridades atipicos com precos erraticos (nao sao singles normais).
JUNK_SET_KEYWORDS = ("jumbo", "countdown calendar", "miscellaneous",
                     "code card", "oversized", "sealed", "collection box")
JUNK_RARITY = ("code card",)


# --------------------------------------------------------------------------- #
def _load_series(min_obs=MIN_OBS, min_price=MIN_PRICE, asof=None):
    """Series de preco por carta (variante primaria, so cartas, preco>=min_price).
    asof: se dado, usa SO precos ate essa data (ponto-no-tempo p/ backtest)."""
    with db.connect() as conn:
        catalog = pd.read_sql_query(
            """SELECT c.card_id, c.name, c.number, c.rarity, c.url, c.image_url,
                      s.name AS set_name, s.release_date
                 FROM cards c JOIN sets s ON s.set_id=c.set_id""", conn)
        prices = pd.read_sql_query(
            """SELECT card_id, variant, date, COALESCE(market,mid,low) AS price
                 FROM price_history WHERE source='tcgplayer'""", conn)
    prices = prices[prices["price"].notna() & (prices["price"] > 0)].copy()
    prices["date"] = pd.to_datetime(prices["date"])
    if asof is not None:
        prices = prices[prices["date"] <= pd.Timestamp(asof)]

    # so cartas (exclui selados: precisa rarity ou number)
    def _ne(s):
        return s.notna() & (s.astype(str).str.strip().replace("None", "") != "")
    is_card = _ne(catalog["rarity"]) | _ne(catalog["number"])
    # remove "sets"/raridades atipicos (jumbo, code card, oversized, ...)
    setl = catalog["set_name"].astype(str).str.lower()
    rarl = catalog["rarity"].astype(str).str.lower()
    junk = setl.apply(lambda s: any(k in s for k in JUNK_SET_KEYWORDS)) | \
        rarl.apply(lambda r: any(k in r for k in JUNK_RARITY))
    card_ids = set(catalog.loc[is_card & ~junk, "card_id"])
    prices = prices[prices["card_id"].isin(card_ids)]

    # variante primaria = padrao (holo/1a ed.), nao a mais cara
    from .features import select_primary
    primary = select_primary(prices).rename(columns={"primary_variant": "pv"})
    prices = prices.merge(primary, on="card_id")
    prices = prices[prices["variant"] == prices["pv"]].sort_values("date")

    series = {}
    for cid, g in prices.groupby("card_id"):
        if len(g) < min_obs:
            continue
        p = g["price"].values.astype(float)
        # suavizacao mediana-de-3: elimina prints isolados (glitches $0 ou absurdos)
        p = pd.Series(p).rolling(3, center=True, min_periods=1).median().values
        if p[-1] < min_price or float(np.median(p)) < min_price:
            continue
        series[int(cid)] = (g["date"].values, p)
    meta = catalog.set_index("card_id")
    log.info("Series p/ lifecycle: %d cartas (>=%d obs, >=$%.0f)",
             len(series), min_obs, min_price)
    return series, meta


# --------------------------------------------------------------------------- #
def detect_one(dates, prices, peak_floor=PEAK_FLOOR,
               trough_floor=TROUGH_FLOOR) -> dict | None:
    n = len(prices)
    if n < MIN_OBS:
        return None
    k = max(2, int(0.65 * n))               # pico na 1a parte (primeiros 65%)
    ep_idx = int(np.argmax(prices[:k]))
    early_peak = float(prices[ep_idx])
    after = prices[ep_idx:]
    tr_idx = ep_idx + int(np.argmin(after))
    trough = float(prices[tr_idx])
    current = float(prices[-1])
    # pisos anti-glitch: topo e fundo tem que ser precos plausiveis
    if early_peak < peak_floor or trough < trough_floor:
        return None

    crash = (early_peak - trough) / early_peak
    if crash > CRASH_MAX:            # >95% quase sempre e dado ruim
        return None
    rec_from_trough = (current - trough) / trough
    cur_vs_peak = current / early_peak - 1.0
    upside_to_peak = early_peak / current - 1.0
    peak_pos = ep_idx / (n - 1)

    L = max(4, int(0.25 * n))               # perna recente
    seg = prices[-L:]
    slope = 0.0
    if (seg > 0).all() and len(seg) >= 3:
        slope = float(np.polyfit(np.arange(len(seg)), np.log(seg), 1)[0])
    months_since_trough = float((dates[-1] - dates[tr_idx]) / np.timedelta64(30, "D"))

    recovering = slope > 0 and rec_from_trough >= REC_FROM_TROUGH_MIN
    has_cycle = crash >= CRASH_MIN and tr_idx > ep_idx and tr_idx < n - 1

    pattern = "none"
    if has_cycle and peak_pos <= 0.6:
        # recovery_now: ja recuperou parte relevante (>=30% do topo), mas ainda abaixo
        if recovering and cur_vs_peak < -0.02 and current >= REC_CURRENT_MIN_FRAC * early_peak:
            pattern = "recovery_now"
        elif cur_vs_peak >= 0:
            pattern = "completed"
        elif not recovering:
            pattern = "crashed_stagnant"
    elif crash >= CRASH_MIN and cur_vs_peak >= 0 and peak_pos <= 0.55:
        pattern = "completed"

    # score de "quao textbook + negociavel"
    liq = np.log10(max(current, 1.0))
    if pattern == "recovery_now":
        score = (crash * 1.2 + rec_from_trough * 1.0 + slope * 8
                 + min(upside_to_peak, 2.0) * 0.6 + liq * 0.3)
    elif pattern == "completed":
        score = crash * 1.0 + min(cur_vs_peak, 3.0) * 1.0 + slope * 4 + liq * 0.3
    elif pattern == "crashed_stagnant":
        score = crash * 1.0 + liq * 0.3 - months_since_trough * 0.01
    else:
        score = 0.0

    return dict(pattern=pattern, early_peak=early_peak, trough=trough,
                current=current, crash=crash, rec_from_trough=rec_from_trough,
                cur_vs_peak=cur_vs_peak, upside_to_peak=upside_to_peak,
                slope=slope, peak_idx=ep_idx, trough_idx=tr_idx,
                peak_pos=peak_pos, months_since_trough=months_since_trough,
                n=n, score=score)


def scan(series) -> list[dict]:
    out = []
    for cid, (d, p) in series.items():
        r = detect_one(d, p)
        if r and r["pattern"] != "none":
            r["card_id"] = cid
            out.append(r)
    return out


# --------------------------------------------------------------------------- #
# Relatorio HTML com graficos de linha grandes
# --------------------------------------------------------------------------- #
def _usd(v):
    return "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"${v:,.0f}"


def _pct(v, signed=True):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return (f"{v*100:+.0f}%" if signed else f"{v*100:.0f}%")


def _chart(dates, prices, m, w=580, h=190):
    pad_l, pad_r, pad_t, pad_b = 10, 10, 14, 20
    n = len(prices)
    xs = [pad_l + (i / (n - 1)) * (w - pad_l - pad_r) for i in range(n)]
    lo, hi = float(min(prices)), float(max(prices))
    rng = (hi - lo) or 1.0

    def yv(p):
        return h - pad_b - (p - lo) / rng * (h - pad_t - pad_b)

    pts = " ".join(f"{xs[i]:.1f},{yv(prices[i]):.1f}" for i in range(n))
    pk_x, pk_y = xs[m["peak_idx"]], yv(m["early_peak"])
    tr_x, tr_y = xs[m["trough_idx"]], yv(m["trough"])
    cur_x, cur_y = xs[-1], yv(prices[-1])
    peak_line = yv(m["early_peak"])
    up = prices[-1] >= prices[m["trough_idx"]]
    color = "var(--up)" if up else "var(--down)"

    def dstr(dt64):
        return pd.Timestamp(dt64).strftime("%b/%y")

    return f'''<svg class="chart" viewBox="0 0 {w} {h}" width="100%" preserveAspectRatio="xMidYMid meet">
  <line x1="{pad_l}" x2="{w-pad_r}" y1="{peak_line:.1f}" y2="{peak_line:.1f}"
        stroke="var(--muted)" stroke-dasharray="4 4" stroke-width="1" opacity=".55"/>
  <text x="{w-pad_r}" y="{peak_line-4:.1f}" text-anchor="end" font-size="9"
        fill="var(--muted)">topo {_usd(m['early_peak'])}</text>
  <polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.8"/>
  <circle cx="{pk_x:.1f}" cy="{pk_y:.1f}" r="4" fill="var(--down)"/>
  <circle cx="{tr_x:.1f}" cy="{tr_y:.1f}" r="4" fill="#4a9eff"/>
  <circle cx="{cur_x:.1f}" cy="{cur_y:.1f}" r="4" fill="var(--accent)"/>
  <text x="{pad_l}" y="{h-6}" font-size="9" fill="var(--muted)">{dstr(dates[0])}</text>
  <text x="{w-pad_r}" y="{h-6}" text-anchor="end" font-size="9" fill="var(--muted)">{dstr(dates[-1])}</text>
</svg>'''


def _card_block(cid, dates, prices, m, meta) -> str:
    row = meta.loc[cid] if cid in meta.index else None
    name = html.escape(str(row["name"])) if row is not None else str(cid)
    setn = html.escape(str(row["set_name"])) if row is not None else ""
    rar = html.escape(str(row["rarity"])) if row is not None and pd.notna(row["rarity"]) else "—"
    url = html.escape(str(row["url"])) if row is not None and pd.notna(row["url"]) else "#"
    rel = str(row["release_date"])[:7] if row is not None and pd.notna(row["release_date"]) else "—"

    if m["pattern"] == "recovery_now":
        headline = f'↑ subindo — falta <b>{_pct(m["upside_to_peak"])}</b> p/ reencostar no topo'
    elif m["pattern"] == "completed":
        headline = f'✓ superou o topo em <b>{_pct(m["cur_vs_peak"])}</b>'
    else:
        headline = f'crashou <b>{_pct(-m["crash"])}</b>, ainda estagnado há {m["months_since_trough"]:.0f} meses'

    return f'''<div class="lc">
  <div class="lc-h">
    <a href="{url}" target="_blank" rel="noopener">{name}</a>
    <span class="lc-set">{setn} · lançado {rel} · {rar}</span>
  </div>
  <div class="lc-head">{headline}</div>
  {_chart(dates, prices, m)}
  <div class="lc-m">
    <span><b>{_usd(m['early_peak'])}</b><i>topo</i></span>
    <span><b>{_usd(m['trough'])}</b><i>fundo</i></span>
    <span><b>{_usd(m['current'])}</b><i>atual</i></span>
    <span><b>{_pct(-m['crash'])}</b><i>crash</i></span>
    <span><b>{_pct(m['rec_from_trough'])}</b><i>do fundo</i></span>
  </div>
</div>'''


SECTIONS = [
    ("recovery_now", "🎯 Em recuperação AGORA — possível entrada",
     "Fizeram pico, crasharam, estagnaram e voltaram a subir, mas ainda estão "
     "ABAIXO do topo anterior. O upside listado é quanto falta para reencostar no "
     "topo (piso da tese; historicamente o breakout costuma superá-lo)."),
    ("completed", "✅ Já completaram o V — superaram o topo (na nossa janela)",
     "Crasharam e depois fizeram nova máxima acima do topo anterior — o padrão "
     "inteiro visível nos dados. Servem de referência do comportamento."),
    ("crashed_stagnant", "⏳ Crasharam e estagnaram — watchlist (ainda não viraram)",
     "Estão na fase de baixa/estagnação. Não viraram ainda; candidatos a vigiar "
     "para pegar o começo da recuperação."),
]


def generate_report(series, meta, hits, top_n=10) -> str:
    by_pat = {}
    for h in hits:
        by_pat.setdefault(h["pattern"], []).append(h)
    for k in by_pat:
        by_pat[k].sort(key=lambda x: x["score"], reverse=True)

    blocks = []
    for pat, title, desc in SECTIONS:
        items = by_pat.get(pat, [])[:top_n]
        cards = "".join(_card_block(it["card_id"], *series[it["card_id"]], it, meta)
                        for it in items)
        blocks.append(f'''<section>
  <h2>{title}</h2><p class="desc">{desc}</p>
  <div class="grid">{cards or '<p class="desc">Nenhuma carta nesta categoria.</p>'}</div>
</section>''')

    run_dt = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    counts = {p: len(by_pat.get(p, [])) for p, _, _ in SECTIONS}
    doc = f'''<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ciclo de Vida — Pokémon TCG — {run_dt}</title>
<style>
:root{{--bg:#0f1419;--panel:#171d26;--line:#26303d;--fg:#e6edf3;--muted:#8b98a5;
  --accent:#f5c518;--up:#2ec26a;--down:#e5534b;--chip:#1f2733;}}
@media(prefers-color-scheme:light){{:root{{--bg:#f6f7f9;--panel:#fff;--line:#e3e7ed;
  --fg:#1a2230;--muted:#5b6673;--accent:#c99700;--chip:#eef1f5;}}}}
:root[data-theme="dark"]{{--bg:#0f1419;--panel:#171d26;--line:#26303d;--fg:#e6edf3;--muted:#8b98a5;--chip:#1f2733;}}
:root[data-theme="light"]{{--bg:#f6f7f9;--panel:#fff;--line:#e3e7ed;--fg:#1a2230;--muted:#5b6673;--chip:#eef1f5;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--fg);
  font:14px/1.5 -apple-system,Segoe UI,Roboto,Arial,sans-serif}}
.wrap{{max-width:1180px;margin:0 auto;padding:24px 18px 80px}}
h1{{font-size:24px;margin:0 0 4px}}.byline{{color:var(--muted);font-size:13px}}
.note{{background:var(--chip);border:1px solid var(--line);border-left:3px solid var(--accent);
  border-radius:8px;padding:12px 14px;margin:16px 0;color:var(--muted);font-size:12.5px}}
section{{background:var(--panel);border:1px solid var(--line);border-radius:12px;
  padding:18px;margin:18px 0}}
h2{{font-size:18px;margin:0 0 4px}}.desc{{color:var(--muted);font-size:12.5px;margin:0 0 14px}}
.grid{{display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(320px,1fr))}}
.lc{{border:1px solid var(--line);border-radius:10px;padding:12px;background:var(--bg)}}
.lc-h a{{color:var(--fg);font-weight:700;text-decoration:none;font-size:14px}}
.lc-h a:hover{{color:var(--accent)}}
.lc-set{{display:block;color:var(--muted);font-size:11px;margin:2px 0}}
.lc-head{{font-size:12px;color:var(--fg);margin:4px 0 6px}}
.chart{{display:block;background:transparent}}
.lc-m{{display:flex;gap:10px;flex-wrap:wrap;margin-top:8px}}
.lc-m span{{display:flex;flex-direction:column;font-variant-numeric:tabular-nums}}
.lc-m b{{font-size:13px}}.lc-m i{{color:var(--muted);font-size:10px;font-style:normal}}
.legend{{display:flex;gap:16px;font-size:11.5px;color:var(--muted);margin-top:8px}}
.dot{{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:4px;vertical-align:middle}}
footer{{color:var(--muted);font-size:11.5px;margin-top:30px;text-align:center}}
.nav{{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 0}}
.nav a{{background:var(--chip);border:1px solid var(--line);border-radius:20px;
  padding:5px 12px;font-size:12.5px;color:var(--fg);text-decoration:none}}
.nav a:hover{{border-color:var(--accent);color:var(--accent)}}
</style></head><body><div class="wrap">
<h1>🔁 Ciclo de Vida da Carta — Pokémon TCG</h1>
<div class="byline">Gerado em {run_dt} · padrão pico→crash→estagnação→recuperação</div>
<nav class="nav"><a href="index.html">📊 Painel principal</a>
  <a href="lifecycle.html">🔁 Ciclo de vida</a>
  <a href="factors.html">📈 Fatores + dormentes</a></nav>
<div class="note"><b>Como ler.</b>
  <span class="legend">
   <span><span class="dot" style="background:var(--down)"></span>pico (topo de referência)</span>
   <span><span class="dot" style="background:#4a9eff"></span>fundo (após o crash)</span>
   <span><span class="dot" style="background:var(--accent)"></span>preço atual</span>
  </span><br>
  A linha tracejada é o nível do topo (alvo de recuperação). <b>Ressalva de dados:</b>
  histórico começa em fev/2024, então o "topo" é o pico DENTRO da nossa janela — o
  pico ORIGINAL de cartas vintage (anos 90/2000) está fora dela. Preço = mercado raw
  TCGplayer (USD). Ranking de padrão técnico, não recomendação. Encontradas:
  {counts.get('recovery_now',0)} em recuperação, {counts.get('completed',0)} completas,
  {counts.get('crashed_stagnant',0)} estagnadas.
</div>
{''.join(blocks)}
<footer>PokemonTCG_Quant · detector de ciclo de vida · uso pessoal.</footer>
</div></body></html>'''

    dbg = config.REPORT_DIR / "debug"
    dbg.mkdir(exist_ok=True)
    out = dbg / "lifecycle.html"      # standalone = debug; o principal e o index.html
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(doc)
    log.info("Relatorio de ciclo de vida salvo: %s", out)
    return str(out)


def run(top_n=10) -> str:
    series, meta = _load_series()
    hits = scan(series)
    log.info("Padroes encontrados: %d", len(hits))
    return generate_report(series, meta, hits, top_n=top_n)
