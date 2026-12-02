# -*- coding: utf-8 -*-
"""
Validacao WALK-FORWARD (fora-da-amostra): o sinal antecipa retorno ou nao?

Metodo (sem look-ahead):
  1. escolhe uma data de corte T (default: 12 meses atras, no snapshot mais proximo);
  2. constroi TODOS os sinais usando SO precos <= T (build_factor_frame(asof=T),
     modelo de fatores treinado no retorno realizado [inicio, T]);
  3. mede o retorno REAL de cada carta de T ate hoje (forward return);
  4. testa se os sinais em T predizem o forward return:
       - IC = correlacao de Spearman(sinal_em_T, forward_return)
       - analise por DECIL (top decil deve render mais que o bottom se ha sinal)
       - carteiras: Dormente(DNA+parado) vs Momentum vs DNA-puro vs UNIVERSO

Se as carteiras baseadas em sinal nao baterem a mediana do universo fora-da-amostra,
o "edge" e ilusao. Este modulo diz isso com numero.
"""
from __future__ import annotations

import html
import logging
import datetime as dt

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from . import config, db, factors, features, scoring, lifecycle
from .lifecycle import JUNK_SET_KEYWORDS, JUNK_RARITY

log = logging.getLogger("pokequant.validate")


def _nearest_snapshot(target: pd.Timestamp) -> pd.Timestamp:
    with db.connect() as conn:
        dts = [pd.Timestamp(r[0]) for r in
               conn.execute("SELECT DISTINCT date FROM price_history ORDER BY date")]
    le = [d for d in dts if d <= target]
    return le[-1] if le else dts[0]


def _load_primary_all(asof: pd.Timestamp, min_price=3.0):
    """Series (variante primaria escolhida ATE asof) da carta ao longo de TODO o
    tempo, p/ medir o retorno futuro. Retorna dict card_id -> (dates, prices)."""
    with db.connect() as conn:
        catalog = pd.read_sql_query(
            "SELECT card_id, number, rarity, set_id FROM cards", conn)
        setnames = pd.read_sql_query("SELECT set_id, name FROM sets", conn)
        prices = pd.read_sql_query(
            """SELECT card_id, variant, date, COALESCE(market,mid,low) AS price
                 FROM price_history WHERE source='tcgplayer'""", conn)
    prices = prices[prices["price"].notna() & (prices["price"] > 0)].copy()
    prices["date"] = pd.to_datetime(prices["date"])
    catalog = catalog.merge(setnames, on="set_id", how="left")

    def _ne(s):
        return s.notna() & (s.astype(str).str.strip().replace("None", "") != "")
    setl = catalog["name"].astype(str).str.lower()
    rarl = catalog["rarity"].astype(str).str.lower()
    junk = setl.apply(lambda s: any(k in s for k in JUNK_SET_KEYWORDS)) | \
        rarl.apply(lambda r: any(k in r for k in JUNK_RARITY))
    keep = set(catalog.loc[(_ne(catalog["rarity"]) | _ne(catalog["number"])) & ~junk,
                           "card_id"])
    prices = prices[prices["card_id"].isin(keep)]

    # variante primaria (padrao) escolhida com dados ATE asof
    prim = features.select_primary(prices[prices["date"] <= asof]) \
        .rename(columns={"primary_variant": "pv"})
    prices = prices.merge(prim, on="card_id")
    prices = prices[prices["variant"] == prices["pv"]].sort_values("date")

    out = {}
    for cid, g in prices.groupby("card_id"):
        p = pd.Series(g["price"].values.astype(float)).rolling(
            3, center=True, min_periods=1).median().values
        out[int(cid)] = (g["date"].values, p)
    return out


def forward_return(asof: pd.Timestamp, end: pd.Timestamp, min_price=3.0) -> pd.DataFrame:
    series = _load_primary_all(asof, min_price)
    rows = []
    a = np.datetime64(asof)
    e = np.datetime64(end)
    for cid, (d, p) in series.items():
        ma = d <= a
        me = d <= e
        if not ma.any() or not me.any():
            continue
        pa = float(p[ma][-1])
        pe = float(p[me][-1])
        if pa < min_price or pa <= 0 or pe <= 0:
            continue
        # exige que o ponto final seja DEPOIS de asof (retorno real p/ frente)
        if d[me][-1] <= a:
            continue
        rows.append({"card_id": cid, "ret_fwd": float(np.log(pe / pa)),
                     "price_asof": pa})
    return pd.DataFrame(rows)


def _stats(s: pd.Series, uni_med: float) -> dict:
    s = pd.to_numeric(s, errors="coerce").dropna()
    n = len(s)
    return {"n": n,
            "med": float(s.median()) if n else np.nan,
            "mean": float(s.mean()) if n else np.nan,
            "hit": float((s > uni_med).mean()) if n else np.nan}


def run_validation(months_back=12, horizon_end=None) -> dict:
    today = pd.Timestamp(dt.date.today())
    asof = _nearest_snapshot(today - pd.Timedelta(days=months_back * 30))
    end = pd.Timestamp(horizon_end) if horizon_end else today

    fwd = forward_return(asof, end)                       # card_id, ret_fwd, price_asof
    # universo negociavel em T (do frame de fatores as-of)
    fdf = factors.add_pred_apprec(factors.build_factor_frame(asof=asof))
    d = fdf.merge(fwd, on="card_id", how="inner")
    d = d[(d["price_asof"].between(4, 400)) & (d["recent_obs"] >= 4)].copy()
    n = len(d)
    if n < 50:
        return {"error": f"amostra pequena ({n})", "asof": str(asof.date())}

    uni_med = float(d["ret_fwd"].median())
    uni_mean = float(d["ret_fwd"].mean())
    d["dna_pct"] = d["pred_apprec_exprice"].rank(pct=True)
    d["r6_pct"] = d["ret_6m"].rank(pct=True)
    fret = d.set_index("card_id")["ret_fwd"]

    def pf(ids):
        ids = set(int(x) for x in ids)
        return _stats(fret[fret.index.isin(ids)], uni_med)

    # --- ids de cada estrategia, calculados SO com dados <= asof ---
    dormant_ids = d.loc[(d["dna_pct"] >= 0.70) & (d["r6_pct"] <= 0.40)
                        & (d["ret_6m"].fillna(9) <= 0.15), "card_id"]
    dna_ids = d.loc[d["dna_pct"] >= 0.80, "card_id"]
    mom_ids = d.loc[d["r6_pct"] >= 0.80, "card_id"]

    # Rankings (scoring principal) as-of
    long_ids = []
    try:
        sdf_a = scoring.compute_scores(features.build_features(asof=asof))
        long_ids = sdf_a.sort_values("score_long", ascending=False).head(30)["card_id"]
    except Exception as exc:                              # noqa: BLE001
        log.warning("ranking as-of falhou: %s", exc)

    # Ciclo de vida as-of
    rec_ids, stag_ids = [], []
    try:
        lc_series, _ = lifecycle._load_series(asof=asof)
        for h in lifecycle.scan(lc_series):
            if h["pattern"] == "recovery_now":
                rec_ids.append(h["card_id"])
            elif h["pattern"] == "crashed_stagnant":
                stag_ids.append(h["card_id"])
    except Exception as exc:                              # noqa: BLE001
        log.warning("lifecycle as-of falhou: %s", exc)

    strategies = [
        ("Dormente (DNA + preço parado)", pf(dormant_ids), True),
        ("Fatores — DNA puro (top 20%)", pf(dna_ids), True),
        ("Rankings — Longo prazo (top 30)", pf(long_ids), True),
        ("Ciclo de vida — recovery_now (virando)", pf(rec_ids), True),
        ("Ciclo de vida — crashed_stagnant (base)", pf(stag_ids), True),
        ("Momentum — já subindo (contraprova)", pf(mom_ids), False),
    ]

    ic = spearmanr(d["pred_apprec_exprice"], d["ret_fwd"]).correlation
    d["dna_decile"] = pd.qcut(d["pred_apprec_exprice"].rank(method="first"),
                              10, labels=False) + 1
    dec = d.groupby("dna_decile")["ret_fwd"].median().reindex(range(1, 11))

    return {
        "asof": str(asof.date()), "end": str(end.date()), "n_universe": n,
        "uni_median": uni_med, "uni_mean": uni_mean,
        "strategies": strategies,
        "ic": float(ic) if ic is not None else np.nan,
        "deciles": {int(k): float(v) for k, v in dec.items() if pd.notna(v)},
    }


# --------------------------------------------------------------------------- #
def _pct(v):
    return "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{(np.exp(v)-1)*100:+.0f}%"


def render_section(v: dict) -> str:
    if "error" in v:
        return f"<p class='desc'>Validação indisponível: {v['error']}.</p>"

    um = v["uni_median"]

    def srow(name, st, is_signal):
        beat = pd.notna(st["med"]) and st["med"] > um
        cls = " style='color:var(--up);font-weight:600'" if is_signal and beat else \
              (" style='color:var(--down)'" if is_signal and st["n"] and not beat else "")
        badge = ("<span class='up'>✓ bateu</span>" if beat else
                 "<span class='down'>✗ perdeu</span>") if is_signal and st["n"] else "—"
        hit = f"{st['hit']*100:.0f}%" if pd.notna(st["hit"]) else "—"
        return (f"<tr><td>{name}</td><td class='num'>{st['n']}</td>"
                f"<td class='num'{cls}>{_pct(st['med'])}</td>"
                f"<td class='num'>{_pct(st['mean'])}</td>"
                f"<td class='num'>{hit}</td><td>{badge}</td></tr>")

    rows = (f"<tr><td><b>UNIVERSO (benchmark)</b></td><td class='num'>{v['n_universe']:,}</td>"
            f"<td class='num'>{_pct(um)}</td><td class='num'>{_pct(v['uni_mean'])}</td>"
            f"<td class='num'>—</td><td>—</td></tr>")
    rows += "".join(srow(nm, st, sig) for nm, st, sig in v["strategies"])

    ic = v["ic"]
    ic_read = ("preditivo" if ic > 0.05 else "fraco/nulo" if ic > -0.02 else "invertido")
    dec = v["deciles"]
    if dec:
        mx = max(abs(x) for x in dec.values()) or 1
        bars = "".join(
            f"<div class='decrow'><span class='decn'>D{k}</span>"
            f"<span class='decbar' style='width:{abs(dec.get(k,0))/mx*100:.0f}%;"
            f"background:{'var(--up)' if dec.get(k,0)>=0 else 'var(--down)'}'></span>"
            f"<span class='decv'>{_pct(dec.get(k))}</span></div>"
            for k in range(1, 11))
    else:
        bars = "<p class='desc'>—</p>"

    return f"""
    <p class="desc"><b>Teste sem look-ahead de CADA lente.</b> Cada estratégia é
    montada usando SÓ dados até <b>{v['asof']}</b>; o retorno é medido depois
    ({v['asof']} → {v['end']}), sobre {v['n_universe']:,} cartas negociáveis. "Bateu" =
    mediana acima do universo. "Acerto" = % das cartas da carteira que bateram a mediana.</p>

    <h3>Cada lente do dashboard — retorno fora-da-amostra (12m)</h3>
    <table><thead><tr><th>Estratégia (selecionada em {v['asof']})</th><th>N</th>
      <th>Mediana</th><th>Média</th><th>Acerto</th><th>Veredito</th></tr></thead>
      <tbody>{rows}</tbody></table>

    <h3 style="margin-top:16px">💰 Arbitragem de gradação — por que NÃO está aqui</h3>
    <p class="desc">A arbitragem não é uma estratégia de "segurar o raw": o retorno vem
    de <b>graduar e vender PSA10</b>. Testá-la exigiria histórico do preço PSA10 ao longo
    do tempo — que <b>não temos</b> (só o snapshot atual). Então ela é um <b>modelo de
    valor esperado</b> (assunções: P(nota), custo, taxa), não um sinal temporal
    backtestável. Sua "validação" é a qualidade das assunções, não um walk-forward.</p>

    <h3 style="margin-top:16px">Poder preditivo do fator (DNA) — retorno por decil</h3>
    <p class="desc">Decis altos (D10) devem render mais que os baixos (D1) se há sinal.
      IC (Spearman sinal↔retorno futuro) = <b>{ic:+.3f}</b> ({ic_read}).</p>
    <div class="decwrap">{bars}</div>
    <p class="desc" style="margin-top:10px"><b>Ressalva:</b> janela única de 12m num
    mercado em alta geral (~2,4 anos de dados no total). Um pequeno look-ahead residual
    nos Rankings (o fator graded usa PSA10 atual). Trate como evidência, não prova.</p>"""


def run(months_back=12) -> dict:
    v = run_validation(months_back)
    log.info("Validacao: asof=%s IC=%.3f dormant_med=%s uni_med=%s",
             v.get("asof"), v.get("ic", float("nan")),
             v.get("dormant", [None, None])[1], v.get("uni_median"))
    return v
