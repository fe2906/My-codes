# -*- coding: utf-8 -*-
"""
Aba ARTE — oportunidades em Illustration Rare (IR) e Special Illustration Rare (SIR).

Tese: essas cartas sao cada vez mais tratadas como mercado de ARTE, onde o nome do
artista pesa. Busca cartas que, na janela de ~1 ano, fizeram PICO -> QUEDA EXPRESSIVA
e estao agora PERTO DO FUNDO (ou com pequena recuperacao apos a queda), dando
preferencia a artistas conhecidos / com boa valorizacao.

Filtro interativo (IR / SIR / ambos) no proprio relatorio (JS).
Artista vem do PokemonPriceTracker (casa exato por card_id), cacheado em cards.artist.
"""
from __future__ import annotations

import html
import logging

import numpy as np
import pandas as pd

from . import config, db
from .features import select_primary

log = logging.getLogger("pokequant.art")

# Ilustradores conhecidos / favoritos de colecionador (nome normalizado, minusculo).
# Lendas, veteranos e ilustradores prolificos de alt-art (era SV) presentes na base,
# + variantes de grafia que aparecem nos dados. Marcam a estrela (★).
KNOWN_ARTISTS = {
    # lendas / veteranos
    "mitsuhiro arita", "mitsuhiro arito", "arita", "ken sugimori",
    "kagemaru himeno", "hideki ishikawa", "haccan", "naoki saito",
    "tomokazu komiya", "sanosuke sakuma", "hitoshi ariga", "atsuko nishida",
    "yuka morii", "mori yuu", "ryota murayama", "ryoto muriyama",
    # prolificos / alt-art SV populares
    "5ban graphics", "takuyoa", "yano keiji", "teeziro", "teziru", "okacheke",
    "jiro sasumo", "jiro sasuma", "akira egawa", "akira komayama", "aky cg works",
    "yukihiro tada", "yukishiro tada", "yoriyuki ikegami", "mashu", "kantaro",
    "kouki saitou", "jerky", "dom", "uninori", "tomowaka", "tika matsuno",
    "souichirou gunjima", "shinya komatsu", "saboteri", "oswaldo kato",
    "mina nakai", "sowsow", "yuu nishida", "toshinao aoki", "toshinoo aoki",
    "shinji kanda", "rond", "rend", "nurikabe", "nurikobe", "nelnal",
    "minaminami take", "kazumasa yasukuni", "keiichiro ito", "james turner",
    "gidora", "bun toujo", "atsushi furusawa", "tetsu kayama", "taira akitsu",
    "narumi sato", "naoyo kimura", "nooyo kimura", "nakamura ippan", "nc empire",
    "miki tanaka", "kurata so", "katsunori sato", "ideka saki", "ikeda saki",
    "atsuya uki", "anesaki dynamic", "anisaki dynamic", "arai kiriko",
    "saino misaki", "kirisaki", "kawayoo", "shibuzoh", "ryuta fuse",
    "planeta mochizuki", "planeta tsuji", "planeta", "mizue", "kyoko umemoto",
    "gemi", "amelicart", "takumi wada", "hyogonosuke", "hygonosuke",
    "megumi mizutani", "shigenori negishi", "en morikura", "en marikura",
    "cona nitanda", "cona nitando", "chorimomo", "choriso", "natsumi yoshida",
    "iori suzuki", "asako ito", "sui", "hasuno", "danc", "otumami", "nakaoka",
    "saya tsuruta", "sumiyoshi kizuki", "satoshi shirai", "adachi shin",
    "yuya oka", "sanchez", "aoki", "0313", "matazo", "susumu maeya",
    "shin nagasawa", "shiburingaru", "takeshi nakamura", "yuriko akase",
    # convidados de peso (mangaka / animadores)
    "kamome shirahama", "kiyotaka oshiyama", "tetsuo hara", "tonji matsuno",
    "tanji matsuno",
}

DROP_MIN = 0.30          # queda pico->fundo minima (expressiva)
OFF_LOW_MAX = 0.40       # atual no maximo 40% acima do fundo (perto do low)
MIN_OBS = 6
PRICE_LO, PRICE_HI = 3.0, 600.0


def _norm(a) -> str:
    s = str(a or "").strip().lower().rstrip(".").strip()   # "Shibuzoh." -> "shibuzoh"
    return " ".join(s.split())                             # colapsa espacos


def load_universe():
    """Cartas IR/SIR com serie de preco (variante principal) + meta + artista."""
    with db.connect() as conn:
        cat = pd.read_sql_query(
            """SELECT c.card_id, c.name, c.number, c.rarity, c.artist, c.url,
                      c.image_url, s.name AS set_name, s.release_date
                 FROM cards c JOIN sets s ON s.set_id=c.set_id
                WHERE LOWER(c.rarity) IN ('illustration rare','special illustration rare')""",
            conn)
        ids = cat["card_id"].tolist()
        if not ids:
            return cat, {}
        prices = pd.read_sql_query(
            f"""SELECT card_id, variant, date, COALESCE(market,mid,low) AS price
                  FROM price_history WHERE source='tcgplayer'
                   AND card_id IN ({','.join('?'*len(ids))})""", conn, params=ids)
    cat["artist"] = cat["artist"].replace(
        {"?": np.nan, "n/a": np.nan})   # verificado sem artista (PPT / ambas as fontes)
    prices = prices[prices["price"].notna() & (prices["price"] > 0)].copy()
    prices["date"] = pd.to_datetime(prices["date"])
    prim = select_primary(prices).rename(columns={"primary_variant": "pv"})
    prices = prices.merge(prim, on="card_id")
    prices = prices[prices["variant"] == prices["pv"]].sort_values("date")
    series = {}
    for cid, g in prices.groupby("card_id"):
        p = pd.Series(g["price"].values.astype(float)).rolling(
            3, center=True, min_periods=1).median().values
        series[int(cid)] = (g["date"].values, p)
    return cat, series


def detect_pattern(dates, prices) -> dict | None:
    """Pico -> queda expressiva -> perto do fundo / pequena recuperacao (janela ~1 ano)."""
    now = dates[-1]
    m = dates >= (now - np.timedelta64(365, "D"))
    d, p = dates[m], prices[m]
    n = len(p)
    if n < MIN_OBS:
        return None
    peak_idx = int(np.argmax(p))
    peak = float(p[peak_idx])
    after = p[peak_idx:]
    tr_idx = peak_idx + int(np.argmin(after))
    trough = float(p[tr_idx])
    current = float(p[-1])
    if peak <= 0 or trough <= 0:
        return None
    max_drop = (peak - trough) / peak            # queda pico->fundo
    drop_now = (peak - current) / peak           # queda pico->atual
    off_low = (current - trough) / trough        # 0 = no fundo
    fits = (max_drop >= DROP_MIN and drop_now >= 0.20 and off_low <= OFF_LOW_MAX
            and peak_idx < tr_idx and peak_idx <= n - 3 and current < peak)
    small_recovery = 0.03 <= off_low <= 0.35
    return dict(peak=peak, trough=trough, current=current, max_drop=max_drop,
                drop_now=drop_now, off_low=off_low, peak_idx=peak_idx,
                tr_idx=tr_idx, n=n, fits=fits, small_recovery=small_recovery)


def _artist_strength(df: pd.DataFrame) -> dict:
    """Score do artista: lista curada (conhecido) + valorizacao media data-driven."""
    d = df[df["artist"].notna()].copy()
    d["appr"] = d["appr"].astype(float)
    g = d.groupby("artist")["appr"].mean()
    mu, sd = g.mean(), g.std()
    out = {}
    for a in df["artist"].dropna().unique():
        known = 1.0 if _norm(a) in KNOWN_ARTISTS else 0.0
        dd = (g.get(a, mu) - mu) / sd if sd and not np.isnan(sd) else 0.0
        out[a] = 0.6 * known + 0.4 * float(np.clip(dd, -2, 2) / 2)
    return out


def rank(top=40) -> pd.DataFrame:
    cat, series = load_universe()
    if not series:
        return pd.DataFrame()
    rows = []
    for cid, (d, p) in series.items():
        if p[-1] < PRICE_LO or p[-1] > PRICE_HI:
            continue
        m = detect_pattern(d, p)
        if not m or not m["fits"]:
            continue
        appr = float(np.log(p[-1] / p[0])) if p[0] > 0 else np.nan   # valorizacao total
        rows.append({"card_id": cid, "appr": appr, "n_obs": len(p), **m})
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows).merge(cat, on="card_id", how="left")

    astr = _artist_strength(df)
    df["artist_score"] = df["artist"].map(astr).fillna(0.0)
    df["known_artist"] = df["artist"].apply(lambda a: _norm(a) in KNOWN_ARTISTS)
    df["liq"] = np.log1p(df["n_obs"]) * np.log1p(df["current"])
    lz = (df["liq"] - df["liq"].mean()) / (df["liq"].std() or 1)

    df["score"] = (df["max_drop"] * 1.0
                   + (1 - np.minimum(df["off_low"], 0.5) / 0.5) * 0.7
                   + df["small_recovery"].astype(float) * 0.25
                   + df["artist_score"] * 0.9
                   + lz.clip(-2, 2) * 0.25)
    df["rar_tag"] = np.where(
        df["rarity"].str.lower() == "special illustration rare", "SIR", "IR")
    return df.sort_values("score", ascending=False).head(top)


def ensure_artist_data():
    """Garante artista cacheado das IR/SIR. 1) PPT (casa exato); 2) pokemontcg.io
    (gratis, casa por nome+numero) para o que o PPT nao cobre. Cacheado: '?'=PPT
    tentou-sem, 'n/a'=as duas fontes tentaram-sem -> nao re-busca."""
    from .sources import pokemonpricetracker as ppt, pokemontcg
    if config.ENABLE_PPT:
        with db.connect() as conn:
            ids = [r[0] for r in conn.execute(
                """SELECT c.card_id FROM cards c
                   WHERE LOWER(c.rarity) IN ('illustration rare','special illustration rare')
                     AND (c.artist IS NULL OR c.artist='')""").fetchall()]
        if ids:
            ppt.ensure_artists(ids)
    # 2a fonte: so busca se ainda ha carentes suficientes (evita fetch inutil semanal)
    with db.connect() as conn:
        n_missing = conn.execute(
            """SELECT COUNT(*) FROM cards WHERE LOWER(rarity) IN
               ('illustration rare','special illustration rare')
                 AND (artist IS NULL OR artist='' OR artist='?')""").fetchone()[0]
    if n_missing >= 10:
        try:
            pokemontcg.fill_irsir_artists()
        except Exception as exc:                   # noqa: BLE001
            log.warning("pokemontcg.io artistas falhou: %s", exc)


# --------------------------------------------------------------------------- #
def _spark(d, p, m, w=150, h=40):
    n = len(p)
    xs = [4 + i / (n - 1) * (w - 8) for i in range(n)]
    lo, hi = float(min(p)), float(max(p))
    rng = (hi - lo) or 1
    yv = lambda v: h - 4 - (v - lo) / rng * (h - 8)
    pts = " ".join(f"{xs[i]:.0f},{yv(p[i]):.0f}" for i in range(n))
    pk = m["peak_idx"]; tr = m["tr_idx"]
    return (f'<svg class="spark" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<polyline fill="none" stroke="var(--muted)" stroke-width="1.4" points="{pts}"/>'
            f'<circle cx="{xs[pk]:.0f}" cy="{yv(p[pk]):.0f}" r="3" fill="var(--down)"/>'
            f'<circle cx="{xs[tr]:.0f}" cy="{yv(p[tr]):.0f}" r="3" fill="#4a9eff"/>'
            f'<circle cx="{xs[-1]:.0f}" cy="{yv(p[-1]):.0f}" r="3" fill="var(--accent)"/></svg>')


def render_section(df: pd.DataFrame, series: dict = None) -> str:
    if df is None or df.empty:
        return ("<p class='desc'>Nenhuma IR/SIR bateu o padrão (pico→queda→perto do "
                "fundo) agora. Rode com PPT ligado p/ ter artista e mais cobertura.</p>")
    if series is None:
        _, series = load_universe()

    def money(v):
        return f"${v:,.0f}" if v >= 1 else f"${v:,.2f}"

    rows = []
    for _, r in df.iterrows():
        cid = int(r["card_id"])
        sp = _spark(*series[cid], r) if cid in series else ""
        art = html.escape(str(r["artist"]) if pd.notna(r["artist"]) else "—")
        star = " ★" if r["known_artist"] else ""
        url = html.escape(str(r.get("url") or "#"))
        rec = "sim" if r["small_recovery"] else "no fundo"
        rows.append(f"""<tr data-rar="{r['rar_tag']}" data-price="{r['current']:.2f}">
          <td class="c"><a href="{url}" target="_blank" rel="noopener">{html.escape(str(r['name']))}</a>
            <div class="sub">{html.escape(str(r['set_name']))}</div></td>
          <td><span class="chip">{r['rar_tag']}</span></td>
          <td><b>{art}</b>{star}</td>
          <td class="num">{money(r['current'])}</td>
          <td class="num down">-{r['max_drop']*100:.0f}%</td>
          <td class="num">+{r['off_low']*100:.0f}%</td>
          <td>{rec}</td>
          <td>{sp}</td>
        </tr>""")

    return f"""
    <p class="desc"><b>Tese de arte:</b> IR/SIR que fizeram <b>pico → queda ≥30%</b> na
    janela de ~1 ano e estão <b>perto do fundo</b> (ou com pequena recuperação), com
    preferência a <b>artistas conhecidos ★</b> / de boa valorização. Preço raw; padrão
    técnico, não recomendação.</p>
    <div class="artfilter">
      <span class="mut">Mostrar:</span>
      <button class="afbtn active" data-f="ALL">Ambos</button>
      <button class="afbtn" data-f="IR">Illustration Rare</button>
      <button class="afbtn" data-f="SIR">Special Illustration Rare</button>
    </div>
    <div class="arttotal">💰 Capital para comprar tudo:
      <b><span id="arttot">—</span></b> · <span id="artcount">—</span> cartas
      <span class="mut">(soma do preço raw das cartas exibidas; atualiza com o filtro)</span></div>
    <table id="arttbl"><thead><tr>
      <th>Carta</th><th>Tipo</th><th>Artista</th><th>Preço</th>
      <th>Queda (pico→fundo)</th><th>Acima do fundo</th><th>Fase</th><th>1 ano</th>
    </tr></thead><tbody>{''.join(rows)}</tbody></table>
    <script>
    (function(){{
      var BRL={config.USD_BRL};
      function fmt(v){{return '$'+Math.round(v).toLocaleString('en-US');}}
      function fmtB(v){{return 'R$'+Math.round(v).toLocaleString('pt-BR');}}
      function upd(){{
        var t=0,n=0;
        document.querySelectorAll('#arttbl tbody tr').forEach(function(tr){{
          if(tr.style.display!=='none'){{t+=parseFloat(tr.dataset.price||0);n++;}}
        }});
        document.getElementById('arttot').textContent=fmt(t)+' ('+fmtB(t*BRL)+')';
        document.getElementById('artcount').textContent=n;
      }}
      var btns=document.querySelectorAll('.afbtn');
      btns.forEach(function(b){{b.addEventListener('click',function(){{
        btns.forEach(x=>x.classList.remove('active')); b.classList.add('active');
        var f=b.dataset.f;
        document.querySelectorAll('#arttbl tbody tr').forEach(function(tr){{
          tr.style.display=(f==='ALL'||tr.dataset.rar===f)?'':'none';
        }});
        upd();
      }});}});
      upd();
    }})();
    </script>"""


def run():
    ensure_artist_data()
    return rank()
