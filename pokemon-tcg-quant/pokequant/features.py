# -*- coding: utf-8 -*-
"""
Engenharia de features a partir das series historicas + catalogo.

Para cada carta (usando a variante de impressao de maior valor) calcula:
  Series de preco:
    mom_1m/3m/6m/12m  -> retorno log na janela (momentum)
    trend_slope       -> inclinacao OLS de log(preco) em anos (regime)
    trend_r2          -> R^2 do ajuste (limpeza/persistencia da tendencia)
    vol               -> desvio-padrao dos retornos log (~6m)
    drawdown          -> quanto esta abaixo do topo movel de 12m (0 = no topo)
    price_now         -> preco de mercado mais recente (USD)
    n_obs, span_days  -> profundidade da serie (confianca)
  Catalogo / escassez:
    set_age_years, era, vintage_premium, set_size, rarity_tier, chase
  Graded (se tier pago ligado):
    grade_premium (PSA10/raw), grade_spread (PSA10/PSA9)
  Liquidez:
    liquidity  -> volume real do eBay (PPT) OU proxy (continuidade + spread)
  Populacao (se opt-in ligado):
    pop_scarcity, pop_growth
"""
from __future__ import annotations

import logging
import datetime as dt

import numpy as np
import pandas as pd

from . import config, db

log = logging.getLogger("pokequant.features")


# --------------------------------------------------------------------------- #
def _load_catalog() -> pd.DataFrame:
    with db.connect() as conn:
        df = pd.read_sql_query(
            """SELECT c.card_id, c.name, c.clean_name, c.number, c.rarity,
                      c.image_url, c.url, s.set_id, s.name AS set_name,
                      s.release_date, s.card_count AS set_size
                 FROM cards c JOIN sets s ON s.set_id=c.set_id""",
            conn,
        )
    return df


def _load_prices() -> pd.DataFrame:
    with db.connect() as conn:
        df = pd.read_sql_query(
            """SELECT card_id, variant, date,
                      COALESCE(market, mid, low) AS price
                 FROM price_history
                WHERE source='tcgplayer'""",
            conn,
        )
    df = df[df["price"].notna() & (df["price"] > 0)]
    df["date"] = pd.to_datetime(df["date"])
    return df


def _load_graded_latest() -> pd.DataFrame:
    with db.connect() as conn:
        df = pd.read_sql_query(
            """SELECT g.* FROM graded_price_history g
                 JOIN (SELECT card_id, MAX(date) md
                         FROM graded_price_history GROUP BY card_id) m
                   ON g.card_id=m.card_id AND g.date=m.md""",
            conn,
        )
    return df


def _load_population() -> pd.DataFrame:
    with db.connect() as conn:
        df = pd.read_sql_query("SELECT * FROM population", conn)
    return df


# --------------------------------------------------------------------------- #
def _rarity_tier(rarity) -> int:
    if not isinstance(rarity, str) or not rarity.strip():
        return config.DEFAULT_RARITY_TIER
    r = rarity.lower()
    best = None
    for kw, tier in config.RARITY_KEYWORDS:
        if kw in r:
            best = tier if best is None else max(best, tier)
    return best if best is not None else config.DEFAULT_RARITY_TIER


def _chase_weight(name) -> float:
    if not isinstance(name, str) or not name.strip():
        return 0.0
    n = name.lower()
    w = 0.0
    for char, weight in config.CHASE_CHARACTERS.items():
        if char in n:
            w = max(w, weight)
    return w


def _price_on_or_before(dates: np.ndarray, prices: np.ndarray,
                        target: np.datetime64) -> float | None:
    mask = dates <= target
    if not mask.any():
        return None
    return float(prices[mask][-1])


def _ts_features(dates: np.ndarray, prices: np.ndarray) -> dict:
    """Features de uma serie (arrays ordenados por data)."""
    out: dict = {}
    now = dates[-1]
    p_now = float(prices[-1])
    out["price_now"] = p_now
    out["n_obs"] = int(len(prices))
    out["span_days"] = int((dates[-1] - dates[0]) / np.timedelta64(1, "D"))

    for label, days in config.WINDOWS.items():
        past = _price_on_or_before(dates, prices, now - np.timedelta64(days, "D"))
        if past and past > 0:
            out[f"mom_{label}"] = float(np.log(p_now / past))
        else:
            out[f"mom_{label}"] = np.nan
    # retorno do PERIODO CHEIO (desde a 1a observacao) = maior janela possivel
    out["mom_full"] = float(np.log(p_now / prices[0])) if prices[0] > 0 else np.nan
    out["span_months"] = float((dates[-1] - dates[0]) / np.timedelta64(30, "D"))

    # Tendencia (OLS de log-preco em anos) e volatilidade nos ultimos ~12m.
    cutoff = now - np.timedelta64(365, "D")
    m = dates >= cutoff
    d12, p12 = dates[m], prices[m]
    if len(p12) >= 4:
        t = (d12 - d12[0]) / np.timedelta64(365, "D")   # anos
        y = np.log(p12)
        slope, intercept = np.polyfit(t, y, 1)
        yhat = slope * t + intercept
        ss_res = np.sum((y - yhat) ** 2)
        ss_tot = np.sum((y - y.mean()) ** 2)
        out["trend_slope"] = float(slope)
        out["trend_r2"] = float(1 - ss_res / ss_tot) if ss_tot > 0 else 0.0
        rets = np.diff(y)
        out["vol"] = float(np.std(rets)) if len(rets) > 1 else np.nan
    else:
        out["trend_slope"] = np.nan
        out["trend_r2"] = np.nan
        out["vol"] = np.nan

    # Drawdown vs topo movel de 12m (0 = no topo, >0 = abaixo).
    if len(p12) >= 2:
        peak = float(np.max(p12))
        out["drawdown"] = float((peak - p_now) / peak) if peak > 0 else 0.0
    else:
        out["drawdown"] = 0.0
    return out


# --------------------------------------------------------------------------- #
# Preferencia de variante p/ escolher a "principal" da carta. A base holo (ou
# 1a edicao no vintage) e o preco de referencia; Reverse Holofoil e paralela e
# costuma ter dado fino/ruidoso -> baixa prioridade. NAO usar "mais cara".
VARIANT_PREF = {
    "1st edition holofoil": 5, "1st edition": 5, "1st edition normal": 5,
    "holofoil": 4, "unlimited holofoil": 4,
    "normal": 3, "unlimited": 3,
    "reverse holofoil": 1, "1st edition reverse holofoil": 1,
}


def select_primary(prices: pd.DataFrame) -> pd.DataFrame:
    """Escolhe a variante principal por carta: maior PREFERENCIA (holo/1a ed. >
    reverse), desempate por mais observacoes (liquidez), depois maior preco.
    Evita pegar reverse-holo caro/glitchado como referencia."""
    p = prices.sort_values("date")
    agg = (p.groupby(["card_id", "variant"])
           .agg(n=("price", "size"), last=("price", "last")).reset_index())
    agg["pref"] = agg["variant"].astype(str).str.lower().map(VARIANT_PREF).fillna(2)
    agg = agg.sort_values(["pref", "n", "last"])
    prim = agg.groupby("card_id").tail(1)[["card_id", "variant"]]
    return prim.rename(columns={"variant": "primary_variant"})


def build_features(asof=None) -> pd.DataFrame:
    """asof: se dado, usa SO precos ate essa data (ponto-no-tempo p/ backtest)."""
    catalog = _load_catalog()
    prices = _load_prices()
    if prices.empty:
        raise RuntimeError("Sem precos no banco. Rode a coleta antes (main run).")
    if asof is not None:
        prices = prices[prices["date"] <= pd.Timestamp(asof)]

    # Remove produtos SELADOS (ETB, tins, trainer kits, booster boxes): o catalogo
    # TCGplayer mistura selados com cartas na mesma categoria. Cartas tem numero de
    # colecao e/ou raridade; selados nao tem nenhum dos dois.
    def _nonempty(s):
        return s.notna() & (s.astype(str).str.strip().replace("None", "") != "")
    is_card = _nonempty(catalog["rarity"]) | _nonempty(catalog["number"])
    card_ids = set(catalog.loc[is_card, "card_id"])
    before = prices["card_id"].nunique()
    prices = prices[prices["card_id"].isin(card_ids)]
    log.info("Filtro cartas (exclui selados): %d -> %d produtos",
             before, prices["card_id"].nunique())

    # Variante principal = a padrao (holo/1a ed.), NAO a mais cara (evita
    # reverse-holo glitchado). Ver select_primary().
    primary = select_primary(prices)
    prices = prices.merge(primary, on="card_id")
    prices = prices[prices["variant"] == prices["primary_variant"]]
    prices = prices.sort_values("date")   # garante ordem p/ .last() e series

    # Filtro de universo: preco minimo + observacoes minimas.
    obs = prices.groupby("card_id").agg(
        n=("price", "size"), last_price=("price", "last"))
    keep = obs[(obs["last_price"] >= config.MIN_MARKET_PRICE_USD) &
               (obs["n"] >= config.MIN_PRICE_OBSERVATIONS)].index
    prices = prices[prices["card_id"].isin(keep)]
    log.info("Universo apos filtro: %d cartas (de %d)",
             prices["card_id"].nunique(), catalog["card_id"].nunique())

    # Features de serie por carta. Suavizacao mediana-3 mata prints isolados
    # (glitches de $0 ou absurdos) - igual aos modulos de fatores/ciclo.
    feats = []
    for cid, grp in prices.sort_values("date").groupby("card_id"):
        d = grp["date"].values
        p = pd.Series(grp["price"].values.astype(float)).rolling(
            3, center=True, min_periods=1).median().values
        f = _ts_features(d, p)
        f["card_id"] = cid
        f["primary_variant"] = grp["primary_variant"].iloc[0]
        feats.append(f)
    fdf = pd.DataFrame(feats)

    # Junta catalogo + features de escassez.
    df = fdf.merge(catalog, on="card_id", how="left")
    today = pd.Timestamp(asof).date() if asof is not None else dt.date.today()

    def _age(rel):
        if not rel:
            return np.nan
        try:
            age = (today - dt.date.fromisoformat(str(rel)[:10])).days / 365.25
            return max(0.0, age)          # sets futuros/pre-venda -> idade 0
        except ValueError:
            return np.nan

    df["set_age_years"] = df["release_date"].apply(_age)
    df["release_year"] = df["release_date"].apply(
        lambda r: int(str(r)[:4]) if r and str(r)[:4].isdigit() else None)
    df["era"] = df["release_year"].apply(config.era_of_year)
    df["vintage_premium"] = df["era"].map(config.ERA_LONGTERM_PREMIUM)
    df["rarity_tier"] = df["rarity"].apply(_rarity_tier)
    df["chase"] = df["name"].apply(_chase_weight)

    # Escassez composta (bruta): idade + raridade + set pequeno + IP.
    inv_size = 1.0 / np.log1p(df["set_size"].clip(lower=1).fillna(200))
    df["scarcity"] = (
        df["set_age_years"].fillna(0) * 0.15
        + df["rarity_tier"] * 0.30
        + df["vintage_premium"].fillna(0.2) * 2.0
        + inv_size * 3.0
        + df["chase"] * 2.0
    )

    # ---- Graded (opcional / pago) --------------------------------------- #
    df["grade_premium"] = np.nan
    df["grade_spread"] = np.nan
    graded = _load_graded_latest()
    if not graded.empty:
        psa10 = graded[(graded.grader == "PSA") & (graded.grade == 10)] \
            .set_index("card_id")["price"]
        psa9 = graded[(graded.grader == "PSA") & (graded.grade == 9)] \
            .set_index("card_id")["price"]
        df = df.set_index("card_id")
        raw = df["price_now"]
        df["grade_premium"] = (psa10 / raw).replace([np.inf, -np.inf], np.nan)
        df["grade_spread"] = (psa10 / psa9).replace([np.inf, -np.inf], np.nan)
        df = df.reset_index()

    # ---- Liquidez ------------------------------------------------------- #
    if not graded.empty and "sales_count" in graded:
        liq = (graded.groupby("card_id")
               .agg(sales=("sales_count", "sum"),
                    vel=("velocity", "mean")).reset_index())
        liq["liquidity_real"] = (liq["sales"].fillna(0)
                                 * (1 + liq["vel"].fillna(0)))
        df = df.merge(liq[["card_id", "liquidity_real"]], on="card_id", how="left")
    else:
        df["liquidity_real"] = np.nan
    # Proxy de liquidez: mais observacoes (serie continua = mais negociada) e
    # nivel de preco (mercado mais ativo). Usado quando nao ha volume real (eBay).
    df["liquidity_proxy"] = np.log1p(df["n_obs"]) * np.log1p(df["price_now"])
    df["liquidity"] = df["liquidity_real"].fillna(df["liquidity_proxy"])

    # ---- Populacao PSA (opcional / opt-in) ------------------------------ #
    df["pop_scarcity"] = np.nan
    df["pop_growth"] = np.nan
    pop = _load_population()
    if not pop.empty:
        latest_snap = pop["snapshot_date"].max()
        cur = (pop[(pop.snapshot_date == latest_snap) & (pop.grader == "PSA")]
               .groupby("card_id")["pop_count"].sum())
        # Escassez de pop: inverso do log da populacao total (menos pop = maior).
        df = df.set_index("card_id")
        df["pop_scarcity"] = (1.0 / np.log1p(cur)).replace(
            [np.inf, -np.inf], np.nan)
        # Crescimento de pop (bearish): compara snapshot mais antigo vs atual.
        snaps = sorted(pop["snapshot_date"].unique())
        if len(snaps) >= 2:
            first = (pop[(pop.snapshot_date == snaps[0]) & (pop.grader == "PSA")]
                     .groupby("card_id")["pop_count"].sum())
            growth = ((cur - first) / first.replace(0, np.nan))
            df["pop_growth"] = growth
        df = df.reset_index()

    log.info("Features prontas: %d cartas x %d colunas", len(df), df.shape[1])
    return df
