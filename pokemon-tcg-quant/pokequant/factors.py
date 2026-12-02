# -*- coding: utf-8 -*-
"""
Estudo de fatores: o que faz uma carta VALORIZAR?

Metodo (cross-section, sobre preco RAW/sem PSA de TODAS as cartas):
  1. target = valorizacao de cada carta = inclinacao anualizada de log(preco)
     na janela (retorno de tendencia). Tambem retorno 6m/12m.
  2. engenharia de dezenas de atributos, incluindo NAO-obvios:
     Gen-1/151, lendario, mitico, eeveelution, starter, pseudo-lendario,
     tipo de tratamento/arte (full art, alt art, secret, gold, illustration
     rare, special illustration, hyper), mecanica (ex/GX/V/VMAX/VSTAR),
     tamanho/idade do set, secret-rare (numero > total), nivel de preco, etc.
  3. descoberta: correlacao de Spearman (direcao) + importancia por
     Gradient Boosting + permutation importance (multivariado, pega interacoes).
  4. roda no UNIVERSO TODO e so nas MODERNAS (2020+) separadamente.
  5. filtra as recentes e liquidas pelos fatores -> oportunidades com200praveis.

PSA nao e filtro: universo e retornos sao preco RAW. PSA10 aparece so como
coluna de referencia quando existe (graded_price_history).
"""
from __future__ import annotations

import re
import logging
import datetime as dt

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.inspection import permutation_importance

from . import config, db, pokedex
from .features import _rarity_tier, select_primary
from .lifecycle import JUNK_SET_KEYWORDS, JUNK_RARITY

log = logging.getLogger("pokequant.factors")

# tratamentos/arte detectados na string de raridade
RARITY_FLAGS = {
    "full_art": ("full art",),
    "alt_art": ("alt art", "alternate art"),
    "secret_rainbow": ("secret", "rainbow"),
    "gold": ("gold",),
    "illustration_rare": ("illustration rare",),
    "special_illustration": ("special illustration",),
    "hyper_rare": ("hyper",),
    "amazing_rare": ("amazing",),
    "radiant": ("radiant",),
    "shiny": ("shiny", "shining"),
    "promo": ("promo",),
    "ultra_rare": ("ultra rare",),
    "double_rare": ("double rare",),
}
# mecanica detectada no nome da carta
MECHANIC_PATTERNS = {
    "is_ex": r"\bex\b",
    "is_gx": r"\bgx\b",
    "is_vmax": r"\bvmax\b",
    "is_vstar": r"\bvstar\b",
    "is_v": r"\bv\b",
    "is_mega": r"\bm\b|mega ",
}

FEATURES = [
    "rarity_tier", "log_price", "log_set_size", "set_age_years",
    "number_above_total", "is_holo_variant", "is_pokemon",
    # tratamentos
    "full_art", "alt_art", "secret_rainbow", "gold", "illustration_rare",
    "special_illustration", "hyper_rare", "amazing_rare", "radiant", "shiny",
    "promo", "ultra_rare", "double_rare",
    # mecanica
    "is_ex", "is_gx", "is_v", "is_vmax", "is_vstar", "is_mega",
    # personagem / nostalgia
    "is_gen1", "is_legendary", "is_mythical", "is_eeveelution", "is_starter",
    "is_pseudo_legendary", "chase",
]

FACTOR_LABELS = {
    "rarity_tier": "Raridade (tier)", "log_price": "Nível de preço",
    "log_set_size": "Tamanho do set (log)", "set_age_years": "Idade do set",
    "number_above_total": "Secret rare (nº > total)",
    "is_holo_variant": "Variante holo", "is_pokemon": "É Pokémon (não Trainer/Energy)",
    "full_art": "Full Art", "alt_art": "Alt Art",
    "secret_rainbow": "Secret/Rainbow", "gold": "Gold", "illustration_rare": "Illustration Rare",
    "special_illustration": "Special Illustration Rare", "hyper_rare": "Hyper Rare",
    "amazing_rare": "Amazing Rare", "radiant": "Radiant", "shiny": "Shiny/Shining",
    "promo": "Promo", "ultra_rare": "Ultra Rare", "double_rare": "Double Rare",
    "is_ex": "Mecânica ex", "is_gx": "Mecânica GX", "is_v": "Mecânica V",
    "is_vmax": "Mecânica VMAX", "is_vstar": "Mecânica VSTAR", "is_mega": "Mega",
    "is_gen1": "Gen 1 (151 originais)", "is_legendary": "Lendário",
    "is_mythical": "Mítico", "is_eeveelution": "Eeveelution",
    "is_starter": "Starter", "is_pseudo_legendary": "Pseudo-lendário",
    "chase": "Personagem chase (IP)",
}


# --------------------------------------------------------------------------- #
def _slope_annual(dates, logp):
    if len(logp) < 4:
        return np.nan
    t = (dates - dates[0]) / np.timedelta64(365, "D")
    if t[-1] <= 0:
        return np.nan
    return float(np.polyfit(t, logp, 1)[0])


def _ret_window(dates, prices, days):
    now = dates[-1]
    mask = dates <= now - np.timedelta64(days, "D")
    if not mask.any():
        return np.nan
    past = prices[mask][-1]
    return float(np.log(prices[-1] / past)) if past > 0 else np.nan


def build_factor_frame(min_obs=12, min_price=3.0, asof=None) -> pd.DataFrame:
    """asof: se dado, usa SO precos ate essa data (ponto-no-tempo p/ backtest).
    Todos os retornos/slope/drawdown ficam relativos a asof (sem look-ahead)."""
    with db.connect() as conn:
        catalog = pd.read_sql_query(
            """SELECT c.card_id, c.name, c.number, c.rarity, c.card_type,
                      c.url, s.name AS set_name, s.release_date,
                      s.card_count AS set_size
                 FROM cards c JOIN sets s ON s.set_id=c.set_id""", conn)
        prices = pd.read_sql_query(
            """SELECT card_id, variant, date, COALESCE(market,mid,low) AS price
                 FROM price_history WHERE source='tcgplayer'""", conn)
        graded = pd.read_sql_query(
            """SELECT g.card_id, g.price FROM graded_price_history g
                 JOIN (SELECT card_id, MAX(date) md FROM graded_price_history
                        GROUP BY card_id) m ON g.card_id=m.card_id AND g.date=m.md
                WHERE g.grader='PSA' AND g.grade=10""", conn)
    prices = prices[prices["price"].notna() & (prices["price"] > 0)].copy()
    prices["date"] = pd.to_datetime(prices["date"])
    if asof is not None:                      # ponto-no-tempo: descarta futuro
        prices = prices[prices["date"] <= pd.Timestamp(asof)]

    # cartas (nao selados) e sem sets atipicos
    def _ne(s):
        return s.notna() & (s.astype(str).str.strip().replace("None", "") != "")
    setl = catalog["set_name"].astype(str).str.lower()
    rarl = catalog["rarity"].astype(str).str.lower()
    junk = setl.apply(lambda s: any(k in s for k in JUNK_SET_KEYWORDS)) | \
        rarl.apply(lambda r: any(k in r for k in JUNK_RARITY))
    card_ids = set(catalog.loc[(_ne(catalog["rarity"]) | _ne(catalog["number"]))
                               & ~junk, "card_id"])
    prices = prices[prices["card_id"].isin(card_ids)]

    # variante primaria (padrao, nao a mais cara - ver features.select_primary)
    primary = select_primary(prices).rename(columns={"primary_variant": "pv"})
    prices = prices.merge(primary, on="card_id")
    prices = prices[prices["variant"] == prices["pv"]].sort_values("date")

    now = pd.Timestamp(asof) if asof is not None else pd.Timestamp(dt.date.today())
    rows = []
    for cid, g in prices.groupby("card_id"):
        if len(g) < min_obs:
            continue
        d = g["date"].values
        p = pd.Series(g["price"].values.astype(float)).rolling(
            3, center=True, min_periods=1).median().values
        if p[-1] < min_price:
            continue
        logp = np.log(p)
        recent_obs = int((g["date"] >= now - pd.Timedelta(days=182)).sum())
        # drawdown vs topo movel de 12m (quanto abaixo da propria maxima recente)
        m12 = p[d >= (d[-1] - np.timedelta64(365, "D"))]
        dd12 = float((np.max(m12) - p[-1]) / np.max(m12)) if len(m12) else np.nan
        # inclinacao da perna recente (ultimos <=6 pontos) - p/ Lane B
        L = min(6, len(p)); seg = p[-L:]
        rslope = (float(np.polyfit(np.arange(L), np.log(seg), 1)[0])
                  if L >= 3 and (seg > 0).all() else np.nan)
        rows.append({
            "card_id": int(cid), "pv": g["pv"].iloc[0],
            "price_now": float(p[-1]), "n_obs": len(p), "recent_obs": recent_obs,
            "target_slope": _slope_annual(d, logp),
            "ret_3m": _ret_window(d, p, 91),
            "ret_6m": _ret_window(d, p, 182),
            "ret_12m": _ret_window(d, p, 365),
            "ret_24m": _ret_window(d, p, 730),
            # retorno do PERIODO CHEIO (desde a 1a observacao) = maior janela possivel
            "ret_full": float(np.log(p[-1] / p[0])) if p[0] > 0 else np.nan,
            "span_months": float((d[-1] - d[0]) / np.timedelta64(30, "D")),
            "vol": float(np.std(np.diff(logp))) if len(logp) > 2 else np.nan,
            "drawdown_12m": dd12, "recent_slope": rslope,
        })
    feat = pd.DataFrame(rows)
    df = feat.merge(catalog, on="card_id", how="left")

    # --- engenharia de atributos ---
    df["log_price"] = np.log(df["price_now"].clip(lower=0.5))
    df["log_set_size"] = np.log(df["set_size"].clip(lower=1).fillna(200))
    df["rarity_tier"] = df["rarity"].apply(_rarity_tier)
    df["is_holo_variant"] = df["pv"].astype(str).str.contains(
        "holo", case=False).astype(int)
    df["is_pokemon"] = _ne(df["card_type"]).astype(int)

    def _age(rel):
        try:
            return max(0.0, (now - pd.Timestamp(str(rel)[:10])).days / 365.25)
        except Exception:
            return np.nan
    df["set_age_years"] = df["release_date"].apply(_age)
    df["release_year"] = df["release_date"].apply(
        lambda r: int(str(r)[:4]) if r and str(r)[:4].isdigit() else np.nan)

    # secret rare: numero da carta > total do set (ex.: 185/172)
    def _above(num):
        m = re.match(r"\s*(\d+)\s*/\s*(\d+)", str(num or ""))
        return int(m and int(m.group(1)) > int(m.group(2))) if m else 0
    df["number_above_total"] = df["number"].apply(_above)

    rl = df["rarity"].astype(str).str.lower()
    for flag, kws in RARITY_FLAGS.items():
        df[flag] = rl.apply(lambda r, kws=kws: int(any(k in r for k in kws)))
    nm = df["name"].astype(str).str.lower()
    for flag, pat in MECHANIC_PATTERNS.items():
        df[flag] = nm.apply(lambda s, pat=pat: int(bool(re.search(pat, s))))
    pk = df["name"].apply(pokedex.flags_for).apply(pd.Series)
    df = pd.concat([df, pk], axis=1)
    from .features import _chase_weight
    df["chase"] = df["name"].apply(_chase_weight)

    # referencia PSA10 (nao e filtro)
    df = df.merge(graded.rename(columns={"price": "psa10_ref"}),
                  on="card_id", how="left")

    df = df[df["target_slope"].notna()]
    log.info("Frame de fatores: %d cartas x %d features", len(df), len(FEATURES))
    return df


# --------------------------------------------------------------------------- #
def discover(df: pd.DataFrame, target="target_slope") -> pd.DataFrame:
    """Spearman + importancia (GBM) + permutation importance p/ cada fator."""
    sub = df.dropna(subset=[target]).copy()
    X = sub[FEATURES].fillna(0.0).astype(float)
    y = sub[target].astype(float)
    # winsoriza o target p/ conter outliers
    lo, hi = y.quantile([0.02, 0.98])
    y = y.clip(lo, hi)

    def _sp(col):
        if X[col].nunique() < 2:
            return np.nan
        return spearmanr(X[col], y).correlation
    spear = {f: _sp(f) for f in FEATURES}

    gbm = GradientBoostingRegressor(
        n_estimators=300, max_depth=3, learning_rate=0.05, subsample=0.8,
        random_state=0)
    gbm.fit(X, y)
    imp = dict(zip(FEATURES, gbm.feature_importances_))
    perm = permutation_importance(gbm, X, y, n_repeats=8, random_state=0,
                                  n_jobs=1)
    perm_imp = dict(zip(FEATURES, perm.importances_mean))

    out = pd.DataFrame({
        "factor": FEATURES,
        "label": [FACTOR_LABELS.get(f, f) for f in FEATURES],
        "spearman": [spear[f] for f in FEATURES],
        "gbm_importance": [imp[f] for f in FEATURES],
        "perm_importance": [perm_imp[f] for f in FEATURES],
        "mean_apprec_if_1": [
            (y[X[f] >= (X[f].median() if X[f].nunique() > 2 else 1)].mean())
            for f in FEATURES],
    })
    out["strength"] = out["perm_importance"].clip(lower=0) + out["gbm_importance"]
    out = out.sort_values("strength", ascending=False).reset_index(drop=True)
    return out


def r2_of_model(df, target="target_slope") -> float:
    sub = df.dropna(subset=[target])
    X = sub[FEATURES].fillna(0.0).astype(float)
    y = sub[target].astype(float)
    lo, hi = y.quantile([0.02, 0.98]); y = y.clip(lo, hi)
    gbm = GradientBoostingRegressor(n_estimators=300, max_depth=3,
                                    learning_rate=0.05, subsample=0.8,
                                    random_state=0)
    # holdout simples 70/30
    n = len(sub); idx = np.arange(n); rng = np.random.RandomState(0)
    rng.shuffle(idx); cut = int(0.7 * n)
    tr, te = idx[:cut], idx[cut:]
    gbm.fit(X.iloc[tr], y.iloc[tr])
    return float(gbm.score(X.iloc[te], y.iloc[te]))


# --------------------------------------------------------------------------- #
def _fit_gbm(train: pd.DataFrame, target="target_slope"):
    X = train[FEATURES].fillna(0.0).astype(float)
    y = train[target].astype(float)
    lo, hi = y.quantile([0.02, 0.98]); y = y.clip(lo, hi)
    gbm = GradientBoostingRegressor(n_estimators=400, max_depth=3,
                                    learning_rate=0.04, subsample=0.8,
                                    random_state=0)
    gbm.fit(X, y)
    return gbm


def add_pred_apprec(df: pd.DataFrame) -> pd.DataFrame:
    """Adiciona pred_apprec (DNA de vencedora) e pred_apprec_exprice (DNA
    NEUTRALIZADO por preco) a TODAS as cartas. Modelo treinado nas modernas
    (2020+). exprice re-preve fixando log_price na mediana e limitando a idade
    do set ao maximo do treino -> DNA de personagem/set/raridade sem o efeito do
    preco atual (que pode estar deprimido)."""
    df = df.copy()
    modern = df[df["release_year"] >= 2020]
    gbm = _fit_gbm(modern)
    X = df[FEATURES].fillna(0.0).astype(float)
    df["pred_apprec"] = gbm.predict(X)
    Xn = X.copy()
    Xn["log_price"] = float(modern["log_price"].median())
    Xn["set_age_years"] = Xn["set_age_years"].clip(
        upper=float(modern["set_age_years"].max()))
    df["pred_apprec_exprice"] = gbm.predict(Xn)
    return df


def screen_recent(df: pd.DataFrame, min_year=2022, price_lo=4.0, price_hi=400.0,
                  min_recent_obs=4, top_n=30) -> pd.DataFrame:
    """
    Aplica o "perfil vencedor" (modelo treinado nas MODERNAS 2020+) a cartas
    RECENTES e LIQUIDAS -> ranking de oportunidades compraveis.
    Liquidez = presente nos snapshots recentes (recent_obs) + faixa de preco
    realista. Preco RAW; PSA10 so como referencia.
    """
    modern = df[df["release_year"] >= 2020]
    gbm = _fit_gbm(modern)

    cand = df[(df["release_year"] >= min_year)
              & (df["price_now"].between(price_lo, price_hi))
              & (df["recent_obs"] >= min_recent_obs)].copy()
    if cand.empty:
        return cand
    Xc = cand[FEATURES].fillna(0.0).astype(float)
    cand["pred_apprec"] = gbm.predict(Xc)

    # blend: perfil de fator (pred) + confirmacao de momentum recente (ret_6m)
    def _z(s):
        s = pd.to_numeric(s, errors="coerce")
        mu, sd = s.mean(), s.std()
        return (s - mu) / sd if sd and not np.isnan(sd) else s * 0.0
    cand["opp_score"] = (0.65 * _z(cand["pred_apprec"])
                         + 0.35 * _z(cand["ret_6m"].fillna(0)))
    cand = cand.sort_values("opp_score", ascending=False)
    return cand.head(top_n)


# --------------------------------------------------------------------------- #
# Tela DORMANT: DNA de vencedora + preco ainda parado (pre-breakout)
# --------------------------------------------------------------------------- #
IP_FLAGS = ["is_gen1", "is_mythical", "is_legendary", "is_eeveelution",
            "is_starter", "is_pseudo_legendary", "special_illustration",
            "alt_art", "full_art"]


def _lifecycle_metrics(min_price=4.0) -> pd.DataFrame:
    """Fase + metricas do detector de ciclo de vida por carta (pisos baixados
    p/ admitir cartas de US$4-15)."""
    from . import lifecycle
    series, _ = lifecycle._load_series(min_obs=lifecycle.MIN_OBS, min_price=min_price)
    rows = []
    for cid, (d, p) in series.items():
        m = lifecycle.detect_one(d, p, peak_floor=5.0, trough_floor=3.0)
        if not m:
            continue
        rows.append({
            "card_id": cid, "lc_pattern": m["pattern"], "lc_crash": m["crash"],
            "lc_cur_vs_peak": m["cur_vs_peak"], "lc_upside": m["upside_to_peak"],
            "lc_rec_from_trough": m["rec_from_trough"],
            "lc_months_trough": m["months_since_trough"], "lc_slope": m["slope"],
            "lc_early_peak": m["early_peak"], "lc_trough": m["trough"],
        })
    return pd.DataFrame(rows)


def _rank(s):
    return pd.to_numeric(s, errors="coerce").rank(pct=True)


def screen_dormant(df: pd.DataFrame, price_lo=4.0, price_hi=400.0,
                   top_a=15, top_b=24):
    """
    Duas pistas de "carta com DNA de vencedora mas preco ainda PARADO":
      Lane A: tem base formada (fase crashed_stagnant / recovery_now inicial)
      Lane B: recente/sem historico (metricas de pico em quarentena; so DNA+dormencia)
    Retorna (lane_a, lane_b). Preco RAW; PSA10 so referencia.
    """
    if "pred_apprec_exprice" not in df.columns:
        df = add_pred_apprec(df)
    d = df.merge(_lifecycle_metrics(price_lo), on="card_id", how="left")

    # gate de IP verdadeiro (evita Trainer/Energy vazando por idade do set)
    ip = (d[IP_FLAGS].sum(axis=1) > 0) | (d["chase"] > 0)
    liq = np.where(d["price_now"] < 15, d["recent_obs"] >= 6, d["recent_obs"] >= 4)
    pool = d[(d["price_now"].between(price_lo, price_hi)) & ip & liq].copy()
    if pool.empty:
        return pool, pool

    RECENT_CUT = 2023        # Lane B = recentes (alvo do usuario: liquidas/faceis)
    # Percentis DENTRO de cada coorte (recentes tem DNA absoluto menor que vintage;
    # rankear no pool todo esvaziaria a Lane B).
    poolA = pool[pool["release_year"] < RECENT_CUT].copy()
    poolB = pool[pool["release_year"] >= RECENT_CUT].copy()
    for P in (poolA, poolB):
        P["r3_pct"] = _rank(P["ret_3m"])
        P["r6_pct"] = _rank(P["ret_6m"])
        P["r12_pct"] = _rank(P["ret_12m"])
        P["dna_pct"] = _rank(P["pred_apprec_exprice"])

    # ---------------- Lane A: CLASSICOS com base formada (pre-2023) ----------
    pat = poolA["lc_pattern"]
    laneA_gate = (
        (poolA["dna_pct"] >= 0.65)
        & (poolA["r6_pct"] <= 0.50) & (poolA["r12_pct"] <= 0.55)
        & (poolA["ret_6m"].fillna(9) <= 0.15) & (poolA["ret_12m"].fillna(9) <= 0.30)
        & pat.isin(["crashed_stagnant", "recovery_now"])
        & (poolA["lc_crash"].between(0.30, 0.80))
        & (poolA["lc_cur_vs_peak"] <= -0.08)
        & (poolA["lc_upside"] >= 0.12)
        & (poolA["lc_slope"] >= -0.03)
        & (poolA["lc_months_trough"].between(3, 24))
    )
    phase_ok = np.where(
        pat == "recovery_now",
        (poolA["lc_slope"] > 0) & (poolA["lc_rec_from_trough"] <= 0.35),
        (poolA["lc_slope"].between(-0.03, 0.03)))
    A = poolA[laneA_gate & phase_ok].copy()

    # ---------------- Lane B: RECENTES 2023+ (alvo) - DNA + preco parado -------
    # Gate AFROUXADO (mais cobertura, menos conviccao). Knobs ajustaveis:
    # "Ainda nao valorizou muito" = 6m E 12m modestos (tetos absolutos apertados).
    LB_DNA, LB_R6_CAP, LB_R12_CAP = 0.50, 0.25, 0.30   # top-50% DNA; 6m<=~+28%; 12m<=~+35%
    # drawdown NAO e gate rigido (inclui "flatliners" que nunca subiram); premiado
    # no score. slope so barra quem esta despencando.
    LB_DD_MIN, LB_SLOPE_MIN = 0.0, -0.04
    # Dormencia definida pelo teto absoluto de 6m/12m + pullback da propria maxima
    # (drawdown) + nao estar despencando (slope). Sem ramo de percentil redundante.
    laneB_gate = (
        (poolB["dna_pct"] >= LB_DNA)
        & (poolB["ret_6m"].fillna(9) <= LB_R6_CAP)     # ainda nao correu forte
        & (poolB["ret_12m"].fillna(9) <= LB_R12_CAP)
        & (poolB["drawdown_12m"].fillna(0) >= LB_DD_MIN)   # recuou da propria maxima
        & (poolB["recent_slope"].fillna(-9) >= LB_SLOPE_MIN)  # nao despencando
    )
    B = poolB[laneB_gate].copy()

    # ---------------- scores ----------------
    def _conf(x):
        c = (0.35 + 0.30 * np.minimum(x["recent_obs"] / 6, 1)
             + 0.25 * np.minimum(x["n_obs"] / 24, 1)
             + 0.10 * x["psa10_ref"].notna())
        c = np.where(x["release_year"] < 2018, c * 0.80, c)
        return np.clip(c, 0, 1)

    if not A.empty:
        A["dormancy"] = 1 - 0.5 * (A["r6_pct"] + A["r12_pct"])
        P = {
            "dna": _rank(A["pred_apprec_exprice"]),
            "room": _rank(A["lc_upside"].clip(upper=1.5)),
            "wash": _rank(A["lc_crash"].clip(upper=0.80)),
            "turn": _rank(A["lc_slope"].clip(-0.02, 0.04)),
            "base": _rank(A["lc_months_trough"].clip(0, 12)),
            "early": 1 - _rank(A["lc_rec_from_trough"].clip(0, 0.5)),
            "stale": _rank((A["lc_months_trough"] - 18).clip(0, 12)),
        }
        phase = np.where((A["lc_pattern"] == "recovery_now") & (A["lc_slope"] > 0),
                         0.05, 0.0)
        A["raw"] = (0.42 * P["dna"] + 0.16 * A["dormancy"] + 0.14 * P["room"]
                    + 0.10 * P["wash"] + 0.08 * P["turn"] + 0.06 * P["base"]
                    + 0.08 * P["early"] - 0.06 * P["stale"] + phase)
        A["score"] = A["raw"] * _conf(A)
        A = A.sort_values("score", ascending=False).head(top_a)

    if not B.empty:
        B["dormancy_s"] = 1 - 0.5 * (B["r3_pct"] + B["r6_pct"])
        B["raw"] = (0.55 * _rank(B["pred_apprec_exprice"]) + 0.25 * B["dormancy_s"]
                    + 0.12 * _rank(B["drawdown_12m"])
                    + 0.08 * _rank(B["recent_slope"].clip(lower=0)))
        confB = np.minimum(_conf(B), 0.70)
        B["score"] = B["raw"] * confB
        B = B.sort_values("score", ascending=False).head(top_b)

    log.info("Dormant: Lane A=%d, Lane B=%d (pool=%d)", len(A), len(B), len(pool))
    return A, B


# --------------------------------------------------------------------------- #
# Relatorio HTML
# --------------------------------------------------------------------------- #
import html as _html


def _pct(v):
    if v is None or (isinstance(v, float) and (np.isnan(v))):
        return "—"
    return f"{v*100:+.0f}%"


def _dir_badge(sp):
    if sp is None or np.isnan(sp):
        return '<span class="mut">~</span>'
    if sp > 0.03:
        return '<span class="up">↑ valoriza mais</span>'
    if sp < -0.03:
        return '<span class="down">↓ valoriza menos</span>'
    return '<span class="mut">~ neutro</span>'


def _factor_table(disc: pd.DataFrame, n=16) -> str:
    rows = []
    for _, r in disc.head(n).iterrows():
        sp = r["spearman"]
        rows.append(f"""<tr>
          <td>{_html.escape(r['label'])}</td>
          <td>{_dir_badge(sp)}</td>
          <td class="num">{'' if sp is None or np.isnan(sp) else f'{sp:+.2f}'}</td>
          <td class="num">{r['perm_importance']:.3f}</td>
          <td class="num">{_pct(r['mean_apprec_if_1'])}</td>
        </tr>""")
    return f"""<table><thead><tr>
      <th>Fator</th><th>Direção</th><th>Spearman</th>
      <th>Import.</th><th>Valoriz. média (grupo)</th>
    </tr></thead><tbody>{''.join(rows)}</tbody></table>"""


def _profile_bullets(disc: pd.DataFrame) -> str:
    pos = disc[(disc["spearman"] > 0.03)].sort_values(
        "perm_importance", ascending=False).head(6)
    neg = disc[(disc["spearman"] < -0.03)].sort_values(
        "perm_importance", ascending=False).head(5)
    p = "".join(f"<li><b>{_html.escape(r['label'])}</b> — valoriza mais "
                f"(média {_pct(r['mean_apprec_if_1'])})</li>"
                for _, r in pos.iterrows())
    n = "".join(f"<li><b>{_html.escape(r['label'])}</b> — valoriza menos "
                f"(média {_pct(r['mean_apprec_if_1'])})</li>"
                for _, r in neg.iterrows())
    return (f'<div class="cols"><div><h4>✅ Puxam para cima</h4><ul>{p}</ul></div>'
            f'<div><h4>⛔ Puxam para baixo</h4><ul>{n}</ul></div></div>')


TAGS = [("is_gen1", "Gen1"), ("is_mythical", "Mítico"), ("is_legendary", "Lendário"),
        ("is_eeveelution", "Eevee"), ("is_starter", "Starter"),
        ("is_pseudo_legendary", "Pseudo"), ("full_art", "FullArt"),
        ("alt_art", "AltArt"), ("special_illustration", "SpecialIllus"),
        ("secret_rainbow", "Secret")]


def _opp_rows(opp: pd.DataFrame) -> str:
    out = []
    for _, r in opp.iterrows():
        chips = "".join(f'<span class="chip">{lbl}</span>'
                        for k, lbl in TAGS if r.get(k, 0) == 1)
        if r.get("chase", 0) > 0:
            chips += '<span class="chip">chase</span>'
        psa = ("$%d" % r["psa10_ref"]) if pd.notna(r.get("psa10_ref")) else "—"
        url = _html.escape(str(r.get("url") or "#"))
        out.append(f"""<tr>
          <td class="c"><a href="{url}" target="_blank" rel="noopener">{_html.escape(str(r['name']))}</a>
            <div class="sub">{_html.escape(str(r['set_name']))}</div></td>
          <td class="num">{int(r['release_year'])}</td>
          <td class="num">${r['price_now']:,.1f}</td>
          <td class="num">{psa}</td>
          <td class="num">{int(r['recent_obs'])}</td>
          <td class="num">{_pct(r['ret_12m'])}</td>
          <td class="num">{_pct(r.get('ret_24m'))}</td>
          <td class="num">{_longret(r)}</td>
          <td>{chips}</td>
        </tr>""")
    return "".join(out)


PHASE_PT = {"crashed_stagnant": "estagnada (base)", "recovery_now": "virando (início)"}


def _chips(r):
    chips = "".join(f'<span class="chip">{lbl}</span>'
                    for k, lbl in TAGS if r.get(k, 0) == 1)
    if r.get("chase", 0) > 0:
        chips += '<span class="chip">chase</span>'
    return chips


def _psa(r):
    return ("$%d" % r["psa10_ref"]) if pd.notna(r.get("psa10_ref")) else "—"


def _dormant_A_rows(A: pd.DataFrame) -> str:
    out = []
    for _, r in A.iterrows():
        url = _html.escape(str(r.get("url") or "#"))
        out.append(f"""<tr>
          <td class="c"><a href="{url}" target="_blank" rel="noopener">{_html.escape(str(r['name']))}</a>
            <div class="sub">{_html.escape(str(r['set_name']))}</div></td>
          <td class="num">{int(r['release_year'])}</td>
          <td>{PHASE_PT.get(r['lc_pattern'], r['lc_pattern'])}</td>
          <td class="num">${r['price_now']:,.1f}</td>
          <td class="num">{_psa(r)}</td>
          <td class="num">{_pctf(-r['lc_crash'])}</td>
          <td class="num">{_pctf(r['lc_cur_vs_peak'])}</td>
          <td class="num up">{_pctf(r['lc_upside'])}</td>
          <td class="num">{_pctf(r['ret_6m'])}</td>
          <td class="num">{_longret(r)}</td>
          <td class="num">{int(round(r['dna_pct']*100))}</td>
          <td>{_chips(r)}</td>
        </tr>""")
    return "".join(out)


def _dormant_B_rows(B: pd.DataFrame) -> str:
    out = []
    for _, r in B.iterrows():
        url = _html.escape(str(r.get("url") or "#"))
        out.append(f"""<tr>
          <td class="c"><a href="{url}" target="_blank" rel="noopener">{_html.escape(str(r['name']))}</a>
            <div class="sub">{_html.escape(str(r['set_name']))}</div></td>
          <td class="num">{int(r['release_year'])}</td>
          <td class="num">${r['price_now']:,.1f}</td>
          <td class="num">{_psa(r)}</td>
          <td class="num">{int(round(r['dna_pct']*100))}</td>
          <td class="num">{_pctf(-r['drawdown_12m'])}</td>
          <td class="num">{_pctf(r['ret_6m'])}</td>
          <td class="num">{_pctf(r.get('ret_12m'))}</td>
          <td class="num">{_longret(r)}</td>
          <td>{_chips(r)}</td>
        </tr>""")
    return "".join(out)


def _pctf(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    return f"{v*100:+.0f}%"


def _longret(r):
    """Retorno do periodo CHEIO (maior janela possivel p/ a carta) + span em anos."""
    rf = r.get("ret_full")
    if rf is None or (isinstance(rf, float) and np.isnan(rf)):
        return "—"
    yrs = (r.get("span_months") or 0) / 12.0
    return f"{rf*100:+.0f}% <span class='sub'>({yrs:.1f}a)</span>"


def generate_report(df, disc_all, disc_modern, opp, laneA=None, laneB=None,
                    meta_r2=None) -> str:
    run_dt = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    med = df["target_slope"].median()

    # ---- seções DORMANT (complemento abaixo do relatório existente) ----
    a_html = (f"""<table><thead><tr>
        <th>Carta</th><th>Ano</th><th>Fase gráfica</th><th>Preço raw</th>
        <th>PSA10 ref</th><th>Crash</th><th>Abaixo do topo</th>
        <th>Falta p/ topo</th><th>6m</th><th>Longo (máx)</th><th>DNA %</th><th>Fatores</th>
      </tr></thead><tbody>{_dormant_A_rows(laneA)}</tbody></table>"""
              if laneA is not None and not laneA.empty
              else '<p class="desc">Nenhuma carta qualificou na Lane A.</p>')
    b_html = (f"""<table><thead><tr>
        <th>Carta</th><th>Ano</th><th>Preço raw</th><th>PSA10 ref</th>
        <th>DNA %</th><th>Queda vs máx 12m</th><th>6m</th><th>12m</th><th>Longo (máx)</th><th>Fatores</th>
      </tr></thead><tbody>{_dormant_B_rows(laneB)}</tbody></table>"""
              if laneB is not None and not laneB.empty
              else '<p class="desc">Nenhuma carta na Lane B.</p>')
    dormant_html = f"""
<section style="border-color:var(--accent)">
  <h2>🪤 Cartas DORMENTES com DNA de vencedora — "comprar antes"</h2>
  <p class="desc"><b>Inverte a tabela acima</b>: em vez de cartas que JÁ subiram,
  aqui o preço <b>ainda não se moveu</b> (retorno no terço mais atrasado do pool),
  mas os <b>atributos batem o perfil vencedor</b> (DNA neutralizado por preço no
  top-30%) E a carta está na <b>fase de acumulação do gráfico</b> (crashou/estagnou
  ou virou há pouco — nunca já rompida). Cruza o modelo de fatores com a metodologia
  de padrão gráfico. Preço raw; PSA10 = referência.</p>
  <h4>Lane A — base gráfica formada (crashou → estagnou / virando)</h4>
  {a_html}
  <h4 style="margin-top:16px">Lane B — recentes 2024–2025 (sem base ainda; só DNA + preço parado + queda da própria máxima)</h4>
  <p class="desc">Métricas de pico em quarentena (histórico curto). Confiança menor, tamanho de posição menor.</p>
  {b_html}
  <p class="desc" style="margin-top:12px"><b>Como agir:</b> DNA % alto = atributos de
  vencedora; "Falta p/ topo" (Lane A) = alvo mínimo de reversão à própria máxima;
  6m baixo/negativo = ainda não correu. Confirme com vendas fechadas antes de comprar;
  "estagnada" é entrada mais cedo (barata) e mais arriscada, "virando" já tem fundo
  confirmado. Não é recomendação.</p>
</section>"""

    doc = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fatores de Valorização — Pokémon TCG — {run_dt}</title>
<style>
:root{{--bg:#0f1419;--panel:#171d26;--line:#26303d;--fg:#e6edf3;--muted:#8b98a5;
  --accent:#f5c518;--up:#2ec26a;--down:#e5534b;--chip:#1f2733;}}
@media(prefers-color-scheme:light){{:root{{--bg:#f6f7f9;--panel:#fff;--line:#e3e7ed;
  --fg:#1a2230;--muted:#5b6673;--accent:#c99700;--chip:#eef1f5;}}}}
:root[data-theme="dark"]{{--bg:#0f1419;--panel:#171d26;--line:#26303d;--fg:#e6edf3;--muted:#8b98a5;--chip:#1f2733;}}
:root[data-theme="light"]{{--bg:#f6f7f9;--panel:#fff;--line:#e3e7ed;--fg:#1a2230;--muted:#5b6673;--chip:#eef1f5;}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);
  font:14px/1.5 -apple-system,Segoe UI,Roboto,Arial,sans-serif}}
.wrap{{max-width:1180px;margin:0 auto;padding:24px 18px 80px}}
h1{{font-size:24px;margin:0 0 4px}}.byline{{color:var(--muted);font-size:13px}}
.note{{background:var(--chip);border:1px solid var(--line);border-left:3px solid var(--accent);
  border-radius:8px;padding:12px 14px;margin:16px 0;color:var(--muted);font-size:12.5px}}
section{{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin:18px 0;overflow-x:auto}}
h2{{font-size:18px;margin:0 0 4px}}h4{{margin:6px 0}}.desc{{color:var(--muted);font-size:12.5px;margin:0 0 12px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{text-align:left;padding:7px 9px;border-bottom:1px solid var(--line);white-space:nowrap;vertical-align:top}}
th{{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.03em}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}
td.c{{white-space:normal;min-width:170px}}td.c a{{color:var(--fg);font-weight:600;text-decoration:none}}
td.c a:hover{{color:var(--accent)}}.sub{{color:var(--muted);font-size:11px}}
.up{{color:var(--up);font-weight:600}}.down{{color:var(--down);font-weight:600}}.mut{{color:var(--muted)}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}.cols ul{{margin:4px 0;padding-left:18px}}
.cols li{{font-size:12.5px;margin:3px 0}}
.chip{{display:inline-block;background:var(--chip);border:1px solid var(--line);border-radius:20px;
  padding:1px 8px;font-size:10.5px;margin:1px 3px 1px 0}}
.tabs{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}
@media(max-width:820px){{.cols,.tabs{{grid-template-columns:1fr}}}}
footer{{color:var(--muted);font-size:11.5px;margin-top:30px;text-align:center}}
.nav{{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 0}}
.nav a{{background:var(--chip);border:1px solid var(--line);border-radius:20px;
  padding:5px 12px;font-size:12.5px;color:var(--fg);text-decoration:none}}
.nav a:hover{{border-color:var(--accent);color:var(--accent)}}
</style></head><body><div class="wrap">
<h1>📈 Fatores de Valorização — Pokémon TCG</h1>
<div class="byline">Gerado em {run_dt} · o que caracterizou cartas que subiram (2024–2026)</div>
<nav class="nav"><a href="index.html">📊 Painel principal</a>
  <a href="lifecycle.html">🔁 Ciclo de vida</a>
  <a href="factors.html">📈 Fatores + dormentes</a></nav>
<div class="note"><b>Método.</b> Regressão cross-section da valorização de cada carta
contra dezenas de atributos. O alvo é a <b>inclinação anualizada do PERÍODO CHEIO</b>
(maior janela disponível por carta) — não uma janela curta. Preço = <b>RAW/sem PSA</b>
de TODAS as ~{len(df):,} cartas (cobertura total; PSA é só referência, não filtro).
Força do fator = importância por Gradient Boosting + permutação; direção = Spearman.
R² fora-da-amostra ≈ <b>{meta_r2:.2f}</b> (atributos explicam ~{int((meta_r2 or 0)*100)}%
da variação). Valorização mediana: {_pct(med)}/ano.
<b>Janelas:</b> como o mercado é ilíquido, as tabelas priorizam 12m / 24m / período-cheio
sobre 3m-6m (ruído). <b>Teto de dados:</b> histórico grátis começa em <b>fev/2024</b>
(≈2,4 anos máx); janelas de +3 anos exigem fonte paga multi-ano (PriceCharting US$49,
fora do orçamento). <b>Descritivo, não garantia</b> — mercado em alta geral no período.</div>

<section><h2>🏆 Perfil vencedor — universo todo</h2>
<p class="desc">O que puxou a valorização para cima e para baixo, controlando pelos demais fatores.</p>
{_profile_bullets(disc_all)}</section>

<section><h2>Fatores lado a lado</h2>
<div class="tabs">
  <div><h4>Universo todo ({len(df):,} cartas)</h4>{_factor_table(disc_all)}</div>
  <div><h4>Só modernas 2020+ ({int((df['release_year']>=2020).sum()):,})</h4>{_factor_table(disc_modern)}</div>
</div></section>

<section><h2>🎯 Oportunidades — cartas RECENTES e LÍQUIDAS que batem o perfil</h2>
<p class="desc">Filtro: lançadas 2022+, preço raw US$4–400, presentes nos snapshots
recentes (líquidas/fáceis de achar). Ranqueadas pelo modelo de fatores (modernas)
+ confirmação de momentum 6m. PSA10 = referência de valor (quando há). Preço = raw.</p>
<table><thead><tr>
  <th>Carta</th><th>Ano</th><th>Preço raw</th><th>PSA10 ref</th>
  <th>Liq.</th><th>12m</th><th>24m</th><th>Longo (máx)</th><th>Fatores</th>
</tr></thead><tbody>{_opp_rows(opp)}</tbody></table>
<p class="desc" style="margin-top:8px">⚠️ Esta tabela é <b>enviesada por momentum</b>
(mostra o que já subiu). Para entrada antecipada, veja a seção destacada abaixo.</p></section>
{dormant_html}
<footer>PokemonTCG_Quant · estudo de fatores · descritivo, não é recomendação · uso pessoal.</footer>
</div></body></html>"""
    dbg = config.REPORT_DIR / "debug"
    dbg.mkdir(exist_ok=True)
    out = dbg / "factors.html"        # standalone = debug; o principal e o index.html
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(doc)
    log.info("Relatorio de fatores salvo: %s", out)
    return str(out)


def _enrich_psa10(frames: list[pd.DataFrame]) -> None:
    """Busca PSA10 (referencia) das cartas das telas e preenche psa10_ref in-place."""
    if not config.ENABLE_PPT:
        return
    ids = sorted({int(x) for f in frames if not f.empty
                  for x in f["card_id"].tolist()})
    if not ids:
        return
    from .sources import pokemonpricetracker as ppt
    ppt.sync_for_cards(ids)
    with db.connect() as conn:
        g = pd.read_sql_query(
            """SELECT g.card_id, g.price AS psa10_new
                 FROM graded_price_history g
                 JOIN (SELECT card_id, MAX(date) md FROM graded_price_history
                        WHERE grader='PSA' AND grade=10 GROUP BY card_id) m
                   ON g.card_id=m.card_id AND g.date=m.md
                WHERE g.grader='PSA' AND g.grade=10""", conn)
    gmap = dict(zip(g["card_id"], g["psa10_new"])) if not g.empty else {}
    for f in frames:
        if f.empty:
            continue
        f["psa10_ref"] = f.apply(
            lambda r: gmap.get(int(r["card_id"]), r.get("psa10_ref")), axis=1)


def run(top_n=30) -> str:
    df = build_factor_frame()
    df = add_pred_apprec(df)
    disc_all = discover(df)
    disc_modern = discover(df[df["release_year"] >= 2020])
    opp = screen_recent(df, top_n=top_n)
    laneA, laneB = screen_dormant(df)

    _enrich_psa10([opp, laneA, laneB])
    r2 = r2_of_model(df)
    return generate_report(df, disc_all, disc_modern, opp, laneA, laneB, meta_r2=r2)
