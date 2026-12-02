"""
Proxy para condição da lavoura via satélite.
Aqui usamos NASA POWER (umidade de solo, radiação, GDD) como proxy da saúde da cultura
e MODIS NDVI via NASA AppEEARS exigiria autenticação — então oferecemos um caminho
alternativo: derivar um "vegetation health proxy" a partir de:
   - GDD acumulado vs janela típica
   - Anomalia de evapotranspiração potencial
   - Soil moisture root-zone (já no módulo weather)

Quem tiver chave do Sentinel Hub pode plugar em `fetch_sentinel_ndvi()`.
"""
from __future__ import annotations
import datetime as dt
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import numpy as np

from config import NASA_POWER_BASE, REGIONS
from modules.http import get_json


def fetch_nasa_power(lat: float, lon: float,
                     start: str, end: str) -> dict | None:
    """NASA POWER ponto-único, parâmetros agrícolas."""
    params = {
        "parameters": ",".join([
            "T2M", "T2M_MAX", "T2M_MIN",
            "PRECTOTCORR",            # precipitação corrigida
            "ALLSKY_SFC_SW_DWN",      # radiação solar superfície
            "GWETROOT",               # umidade root-zone (0-1)
            "GWETTOP",                # umidade superficial
            "EVPTRNS",                # evapotranspiração
        ]),
        "community":  "AG",
        "longitude":  lon,
        "latitude":   lat,
        "start":      start.replace("-", ""),
        "end":        end.replace("-", ""),
        "format":     "JSON",
    }
    return get_json(NASA_POWER_BASE, params=params, ttl=60 * 60 * 6)


def _power_to_df(payload: dict) -> pd.DataFrame | None:
    if not payload or "properties" not in payload:
        return None
    p = payload["properties"].get("parameter", {})
    if not p:
        return None
    df = pd.DataFrame(p)
    df.index = pd.to_datetime(df.index, format="%Y%m%d", errors="coerce")
    df = df.replace(-999, np.nan)
    return df


def gdd(series_tmin: pd.Series, series_tmax: pd.Series,
        base: float = 0.0, cap: float = 30.0) -> pd.Series:
    """Growing Degree Days clássico para trigo (base 0°C, cap 30°C)."""
    tmean = ((series_tmin.clip(lower=base) + series_tmax.clip(upper=cap)) / 2).clip(lower=base)
    return tmean


def vegetation_proxy(region, days: int = 60) -> dict:
    """Combina sinais de POWER em um proxy de vigor da cultura."""
    end   = dt.date.today() - dt.timedelta(days=2)  # POWER tem lag ~2 dias
    start = end - dt.timedelta(days=days)
    payload = fetch_nasa_power(region.lat, region.lon, start.isoformat(), end.isoformat())
    df = _power_to_df(payload)
    if df is None or df.empty:
        return {"region": region.name, "error": "sem dados NASA POWER"}

    # GDD acumulado
    if "T2M_MIN" in df and "T2M_MAX" in df:
        gdd_acc = float(gdd(df["T2M_MIN"], df["T2M_MAX"]).sum())
    else:
        gdd_acc = None

    sm_root = float(df["GWETROOT"].mean()) if "GWETROOT" in df else None
    sm_top  = float(df["GWETTOP"].mean())  if "GWETTOP"  in df else None
    rad     = float(df["ALLSKY_SFC_SW_DWN"].mean()) if "ALLSKY_SFC_SW_DWN" in df else None
    et      = float(df["EVPTRNS"].sum()) if "EVPTRNS" in df else None
    prec    = float(df["PRECTOTCORR"].sum()) if "PRECTOTCORR" in df else None

    # Heurística simples para "vigor"
    vigor = 50
    if sm_root is not None:
        if sm_root > 0.55:    vigor += 20
        elif sm_root > 0.40:  vigor += 10
        elif sm_root < 0.20:  vigor -= 25
        elif sm_root < 0.30:  vigor -= 10
    if rad is not None:
        if rad < 12:          vigor -= 5
        if rad > 20:          vigor += 5
    if prec is not None and prec < 30:
        vigor -= 10
    vigor = max(0, min(100, vigor))

    return {
        "region":           region.name,
        "country":          region.country,
        "weight":           region.weight,
        "window_days":      days,
        "gdd_accumulated":  gdd_acc,
        "soil_moist_top":   sm_top,
        "soil_moist_root":  sm_root,
        "radiation_avg":    rad,
        "et_total_mm":      et,
        "precip_total_mm":  prec,
        "vigor_proxy":      int(vigor),
    }


def scan_all_regions(days: int = 60) -> pd.DataFrame:
    rows = []
    for r in REGIONS:
        try:
            rows.append(vegetation_proxy(r, days=days))
        except Exception as e:
            print(f"[satellite] erro {r.name}: {e}")
    return pd.DataFrame(rows)


# -----------------------------------------------------------------------------
# Hook opcional: Sentinel Hub (requer SH_CLIENT_ID e SH_CLIENT_SECRET)
# -----------------------------------------------------------------------------
def fetch_sentinel_ndvi(lat: float, lon: float, days: int = 30) -> dict | None:
    """Placeholder. Caso o usuário forneça credenciais Sentinel Hub, implementar OAuth + Statistical API."""
    cid = os.getenv("SH_CLIENT_ID")
    csec = os.getenv("SH_CLIENT_SECRET")
    if not (cid and csec):
        return None
    # Implementação real requer sentinelhub-py — deixada como ponto de extensão.
    return None
