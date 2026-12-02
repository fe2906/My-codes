"""
Oferta global de trigo: estoques, produção, área plantada.
Fontes:
  - USDA NASS (área e produção EUA) — opcional, exige USDA_NASS_KEY
  - World Bank API (séries históricas longas, sem chave)
  - FAOSTAT bulk (área colhida) — exige download, mantido como TODO
Como fallback sempre presente, mantemos baseline estática WASDE recente que o
usuário pode atualizar manualmente quando o relatório mensal sai.
"""
from __future__ import annotations
import datetime as dt
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd

from config import USDA_NASS_KEY, USDA_NASS_BASE, WORLD_BANK_API, CACHE_TTL
from modules.http import get_json


# -----------------------------------------------------------------------------
# Baseline WASDE — Tabela manual; substituir após cada relatório (USDA dia 10 mês)
# Unidade: milhões de toneladas métricas. Valores ilustrativos da safra 2025/26.
# -----------------------------------------------------------------------------
WASDE_BASELINE = {
    "as_of":       "2025-12 WASDE",
    "world_prod":  798.0,
    "world_use":   805.0,
    "world_stocks_ending": 258.0,
    "stocks_use_pct":   258.0 / 805.0 * 100,
    "stocks_use_excl_china_pct": (258.0 - 135.0) / (805.0 - 150.0) * 100,
    "top_exporters_mt": {
        "Russia": 51.0, "EU": 35.0, "Australia": 25.0, "USA": 22.0,
        "Canada": 24.0, "Ukraine": 18.0, "Argentina": 11.0,
    },
    "top_importers_mt": {
        "Egypt": 13.0, "Indonesia": 11.5, "China": 11.0, "Turkey": 10.0,
        "Algeria": 8.5, "Philippines": 7.0, "Brazil": 7.0,
    },
}


# -----------------------------------------------------------------------------
# USDA NASS — área plantada e estoques EUA
# -----------------------------------------------------------------------------
def usda_nass_area_planted(year: int | None = None) -> dict | None:
    if not USDA_NASS_KEY:
        return None
    yr = year or dt.date.today().year
    params = {
        "key": USDA_NASS_KEY,
        "commodity_desc": "WHEAT",
        "statisticcat_desc": "AREA PLANTED",
        "agg_level_desc": "NATIONAL",
        "year": yr,
        "format": "JSON",
    }
    return get_json(USDA_NASS_BASE, params=params, ttl=CACHE_TTL["supply"])


def usda_nass_production(year: int | None = None) -> dict | None:
    if not USDA_NASS_KEY:
        return None
    yr = year or dt.date.today().year
    params = {
        "key": USDA_NASS_KEY,
        "commodity_desc": "WHEAT",
        "statisticcat_desc": "PRODUCTION",
        "agg_level_desc": "NATIONAL",
        "year": yr,
        "format": "JSON",
    }
    return get_json(USDA_NASS_BASE, params=params, ttl=CACHE_TTL["supply"])


# -----------------------------------------------------------------------------
# World Bank — séries longas de produção e área colhida (indicador AG.PRD.CROP.XD
# é índice; usamos AG.YLD.CREL.KG para rendimento de cereais).
# -----------------------------------------------------------------------------
def worldbank_cereal_yield(country: str = "WLD", years: int = 15) -> pd.DataFrame | None:
    """Yield (kg/ha) — proxy de produtividade. country pode ser ISO3 ou WLD."""
    end = dt.date.today().year
    start = end - years
    url = f"{WORLD_BANK_API}/country/{country}/indicator/AG.YLD.CREL.KG"
    params = {"format": "json", "per_page": 1000, "date": f"{start}:{end}"}
    payload = get_json(url, params=params, ttl=CACHE_TTL["supply"])
    if not payload or not isinstance(payload, list) or len(payload) < 2:
        return None
    rows = payload[1]
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df["date"] = df["date"].astype(int)
    df = df[["date", "value"]].dropna().sort_values("date")
    df.columns = ["year", "yield_kg_ha"]
    return df


def yield_trend(country: str = "WLD", years: int = 15) -> dict | None:
    df = worldbank_cereal_yield(country, years=years)
    if df is None or len(df) < 5:
        return None
    last  = float(df["yield_kg_ha"].iloc[-1])
    first = float(df["yield_kg_ha"].iloc[0])
    cagr  = (last / first) ** (1 / max(len(df) - 1, 1)) - 1
    return {
        "country": country,
        "years": int(df["year"].iloc[0]),
        "to":    int(df["year"].iloc[-1]),
        "yield_last": last,
        "yield_first": first,
        "cagr_pct": round(cagr * 100, 2),
    }


def supply_snapshot() -> dict:
    out = {"baseline": WASDE_BASELINE}
    # Yield trends de alguns países-chave
    out["yield_trends"] = {}
    for c in ("WLD", "RUS", "UKR", "USA", "FRA", "AUS", "CAN", "ARG"):
        t = yield_trend(c, years=15)
        if t:
            out["yield_trends"][c] = t

    # USDA NASS se disponível
    nass = usda_nass_area_planted()
    if nass and "data" in nass:
        try:
            df = pd.DataFrame(nass["data"])
            if "Value" in df:
                df["Value_num"] = pd.to_numeric(df["Value"].str.replace(",", ""), errors="coerce")
                total = df["Value_num"].sum()
                out["usa_area_planted_acres"] = float(total) if pd.notna(total) else None
        except Exception as e:
            print(f"[supply] erro USDA NASS: {e}")

    # Sinais de aperto
    su  = out["baseline"]["stocks_use_pct"]
    su_ex = out["baseline"]["stocks_use_excl_china_pct"]
    out["tightness"] = {
        "stocks_use_pct": round(su, 1),
        "stocks_use_excl_china_pct": round(su_ex, 1),
        "verdict": "apertado" if su_ex < 18 else ("equilibrado" if su_ex < 22 else "confortável"),
    }
    return out
