"""
Clima e estresse hídrico nas regiões produtoras.
Fonte: Open-Meteo (sem chave, gratuito).
- Previsão 16 dias: temperatura, precipitação, umidade, vento.
- Arquivo histórico: anomalias vs normal climatológica (30y).
Calcula índices: SPI-30d, déficit hídrico, dias quentes, anomalia de temperatura.
"""
from __future__ import annotations
import datetime as dt
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import numpy as np
import pandas as pd

from config import (
    REGIONS, OPEN_METEO_BASE, OPEN_METEO_ARCHIVE, CACHE_TTL
)
from modules.http import get_json


# -----------------------------------------------------------------------------
# Fetch helpers
# -----------------------------------------------------------------------------
def fetch_forecast(lat: float, lon: float) -> dict | None:
    params = {
        "latitude":  lat,
        "longitude": lon,
        "daily": ",".join([
            "temperature_2m_max",
            "temperature_2m_min",
            "temperature_2m_mean",
            "precipitation_sum",
            "et0_fao_evapotranspiration",
            "relative_humidity_2m_mean",
            "wind_speed_10m_max",
            "soil_moisture_0_to_10cm_mean",
            "soil_moisture_28_to_100cm_mean",
        ]),
        "forecast_days": 16,
        "past_days": 30,
        "timezone": "UTC",
    }
    return get_json(OPEN_METEO_BASE, params=params, ttl=CACHE_TTL["weather_forecast"])


def fetch_archive(lat: float, lon: float,
                  start: str, end: str) -> dict | None:
    params = {
        "latitude":  lat,
        "longitude": lon,
        "start_date": start,
        "end_date":   end,
        "daily": ",".join([
            "temperature_2m_max",
            "temperature_2m_min",
            "temperature_2m_mean",
            "precipitation_sum",
            "et0_fao_evapotranspiration",
        ]),
        "timezone": "UTC",
    }
    return get_json(OPEN_METEO_ARCHIVE, params=params, ttl=CACHE_TTL["weather_archive"])


# -----------------------------------------------------------------------------
# Métricas por região
# -----------------------------------------------------------------------------
def _df_from_daily(daily: dict) -> pd.DataFrame | None:
    if not daily or "time" not in daily:
        return None
    df = pd.DataFrame(daily)
    df["time"] = pd.to_datetime(df["time"])
    return df.set_index("time")


def region_metrics(region) -> dict:
    today = dt.date.today()
    # Janela de normais: 1991–2020, mesmos dias-do-ano
    fc = fetch_forecast(region.lat, region.lon)
    if fc is None:
        return {"region": region.name, "country": region.country, "error": "sem dados forecast"}

    daily = fc.get("daily", {})
    df = _df_from_daily(daily)
    if df is None:
        return {"region": region.name, "country": region.country, "error": "sem série diária"}

    past = df.loc[df.index.date < today]
    fcst = df.loc[df.index.date >= today]

    # ------------------------------------------------------------------
    # Janela 30 dias passados — estresse hídrico e calor
    # ------------------------------------------------------------------
    p30  = past.tail(30)
    precip_30  = float(p30["precipitation_sum"].sum())                      if "precipitation_sum" in p30 else None
    et0_30     = float(p30["et0_fao_evapotranspiration"].sum())             if "et0_fao_evapotranspiration" in p30 else None
    deficit_30 = (precip_30 - et0_30) if (precip_30 is not None and et0_30 is not None) else None
    tmean_30   = float(p30["temperature_2m_mean"].mean())                   if "temperature_2m_mean" in p30 else None
    tmax_30    = float(p30["temperature_2m_max"].mean())                    if "temperature_2m_max" in p30 else None
    hot_days   = int((p30["temperature_2m_max"] > 32).sum())                if "temperature_2m_max" in p30 else None
    frost_days = int((p30["temperature_2m_min"] < 0).sum())                 if "temperature_2m_min" in p30 else None
    rh_30      = float(p30["relative_humidity_2m_mean"].mean())             if "relative_humidity_2m_mean" in p30 else None
    sm_top     = float(p30["soil_moisture_0_to_10cm_mean"].mean())          if "soil_moisture_0_to_10cm_mean" in p30 else None
    sm_root    = float(p30["soil_moisture_28_to_100cm_mean"].mean())        if "soil_moisture_28_to_100cm_mean" in p30 else None

    # ------------------------------------------------------------------
    # Forecast 16 dias — chuva esperada e ondas de calor
    # ------------------------------------------------------------------
    precip_fc  = float(fcst["precipitation_sum"].sum())                     if "precipitation_sum" in fcst else None
    tmax_fc    = float(fcst["temperature_2m_max"].max())                    if "temperature_2m_max" in fcst else None
    hot_fc     = int((fcst["temperature_2m_max"] > 32).sum())               if "temperature_2m_max" in fcst else None
    dry_run    = _max_consecutive_dry(fcst.get("precipitation_sum", pd.Series(dtype=float)))

    # ------------------------------------------------------------------
    # Anomalia vs normal climatológica (3 décadas de média do mesmo período do ano)
    # ------------------------------------------------------------------
    anom = _climate_anomaly(region, today)

    # ------------------------------------------------------------------
    # Score de estresse (0=ok, 100=crítico)
    # ------------------------------------------------------------------
    score = _stress_score(
        deficit_30=deficit_30,
        precip_30=precip_30,
        tmean_anom=anom.get("tmean_anom"),
        precip_anom_pct=anom.get("precip_anom_pct"),
        hot_days=hot_days,
        precip_fc=precip_fc,
        dry_run=dry_run,
        sm_root=sm_root,
    )

    return {
        "region":          region.name,
        "country":         region.country,
        "weight":          region.weight,
        "crop_calendar":   region.crop_calendar,
        "phase":           _crop_phase(region, today),
        "precip_30d_mm":   precip_30,
        "et0_30d_mm":      et0_30,
        "deficit_30d_mm":  deficit_30,
        "tmean_30d_c":     tmean_30,
        "tmax_30d_c":      tmax_30,
        "hot_days_30d":    hot_days,
        "frost_days_30d":  frost_days,
        "rh_30d_pct":      rh_30,
        "soil_moist_top":  sm_top,
        "soil_moist_root": sm_root,
        "precip_fc_16d_mm":precip_fc,
        "tmax_fc_c":       tmax_fc,
        "hot_days_fc_16d": hot_fc,
        "max_dry_run_fc":  dry_run,
        "tmean_anom_c":    anom.get("tmean_anom"),
        "precip_anom_pct": anom.get("precip_anom_pct"),
        "stress_score":    score,
    }


def _max_consecutive_dry(s: pd.Series, threshold: float = 1.0) -> int | None:
    if s is None or len(s) == 0:
        return None
    run = best = 0
    for v in s.fillna(0):
        if v < threshold:
            run += 1
            best = max(best, run)
        else:
            run = 0
    return int(best)


def _climate_anomaly(region, today: dt.date) -> dict:
    """Compara últimos 30 dias com a média do mesmo período em 1991–2020."""
    end   = today
    start = today - dt.timedelta(days=30)

    cur = fetch_archive(region.lat, region.lon,
                        start.isoformat(), end.isoformat())
    if not cur or "daily" not in cur:
        return {}
    cur_df = _df_from_daily(cur["daily"])

    norms_t, norms_p = [], []
    for y in range(1991, 2021):
        s = dt.date(y, start.month, start.day) if start.month != 2 or start.day != 29 else dt.date(y, 2, 28)
        e = dt.date(y, end.month, end.day) if end.month != 2 or end.day != 29 else dt.date(y, 2, 28)
        h = fetch_archive(region.lat, region.lon, s.isoformat(), e.isoformat())
        if not h or "daily" not in h:
            continue
        hd = _df_from_daily(h["daily"])
        if hd is None or hd.empty:
            continue
        if "temperature_2m_mean" in hd:
            norms_t.append(float(hd["temperature_2m_mean"].mean()))
        if "precipitation_sum" in hd:
            norms_p.append(float(hd["precipitation_sum"].sum()))

    out = {}
    if norms_t and cur_df is not None and "temperature_2m_mean" in cur_df:
        cur_t = float(cur_df["temperature_2m_mean"].mean())
        out["tmean_anom"] = round(cur_t - float(np.mean(norms_t)), 2)
    if norms_p and cur_df is not None and "precipitation_sum" in cur_df:
        cur_p = float(cur_df["precipitation_sum"].sum())
        norm_p = float(np.mean(norms_p))
        if norm_p > 0:
            out["precip_anom_pct"] = round((cur_p / norm_p - 1) * 100, 1)
    return out


def _crop_phase(region, today: dt.date) -> str:
    """Em que fase fenológica (aproximada) a região está hoje."""
    m = today.month
    sow_window = set()
    for sm in region.sow_months:
        sow_window.update([(sm - 1) % 12 + 1, sm])
    harvest_window = set(region.harvest_months)
    if m in sow_window:
        return "plantio"
    if m in harvest_window:
        return "colheita"
    # Florescimento/enchimento ~ 1-2 meses antes da colheita
    pre_harvest = {((h - 1) - 1) % 12 + 1 for h in region.harvest_months}
    pre_harvest |= {((h - 2) - 1) % 12 + 1 for h in region.harvest_months}
    if m in pre_harvest:
        return "florescimento/enchimento"
    return "vegetativo"


def _stress_score(*, deficit_30, precip_30, tmean_anom, precip_anom_pct,
                  hot_days, precip_fc, dry_run, sm_root) -> int:
    """Combina sinais em um score 0-100 (>60 = situação preocupante)."""
    pts = 0
    if deficit_30 is not None and deficit_30 < -40: pts += 20
    elif deficit_30 is not None and deficit_30 < -20: pts += 10
    if precip_anom_pct is not None and precip_anom_pct < -40: pts += 15
    elif precip_anom_pct is not None and precip_anom_pct < -20: pts += 8
    if tmean_anom is not None and tmean_anom > 3:   pts += 15
    elif tmean_anom is not None and tmean_anom > 1.5: pts += 7
    if hot_days is not None and hot_days >= 7:      pts += 10
    if precip_fc is not None and precip_fc < 10:    pts += 10
    if dry_run is not None and dry_run >= 10:       pts += 10
    if sm_root is not None and sm_root < 0.15:      pts += 15
    elif sm_root is not None and sm_root < 0.20:    pts += 7
    return min(pts, 100)


def scan_all_regions() -> pd.DataFrame:
    rows = []
    for r in REGIONS:
        try:
            rows.append(region_metrics(r))
        except Exception as e:
            print(f"[weather] erro em {r.name}: {e}")
    df = pd.DataFrame(rows)
    return df


def weighted_global_stress(df: pd.DataFrame) -> float:
    """Stress score ponderado pela participação na produção global."""
    if df.empty or "stress_score" not in df:
        return float("nan")
    valid = df.dropna(subset=["stress_score", "weight"])
    if valid.empty:
        return float("nan")
    return float((valid["stress_score"] * valid["weight"]).sum() / valid["weight"].sum())


def weighted_climate_stress_excluding(df: pd.DataFrame, exclude_countries: set) -> float:
    """Stress climático global excluindo certos países (e.g. zonas de guerra).
    Útil para responder 'a SECA está pressionando o preço?' sem ser contaminado
    por Rússia/Ucrânia, onde o driver real é geopolítico."""
    if df.empty or "stress_score" not in df:
        return float("nan")
    valid = df.dropna(subset=["stress_score", "weight"])
    valid = valid[~valid["country"].isin(exclude_countries)]
    if valid.empty:
        return float("nan")
    return float((valid["stress_score"] * valid["weight"]).sum() / valid["weight"].sum())


def country_climate_summary(df: pd.DataFrame, country: str) -> dict:
    """Agrega o clima de um país: stress médio (ponderado), forecast, fases."""
    if df is None or df.empty:
        return {}
    cd = df[df["country"] == country].dropna(subset=["stress_score"])
    if cd.empty:
        return {"country": country, "n_regions": 0}
    w = cd["weight"].sum()
    out = {
        "country":            country,
        "n_regions":          int(len(cd)),
        "total_weight_pct":   float(w),
        "stress_weighted":    float((cd["stress_score"] * cd["weight"]).sum() / w),
        "deficit_30d_avg":    float(cd["deficit_30d_mm"].mean())   if "deficit_30d_mm" in cd else None,
        "precip_30d_avg":     float(cd["precip_30d_mm"].mean())    if "precip_30d_mm" in cd else None,
        "precip_fc_16d_avg":  float(cd["precip_fc_16d_mm"].mean()) if "precip_fc_16d_mm" in cd else None,
        "tmax_30d_avg":       float(cd["tmax_30d_c"].mean())       if "tmax_30d_c" in cd else None,
        "hot_days_30d_avg":   float(cd["hot_days_30d"].mean())     if "hot_days_30d" in cd else None,
        "soil_moist_root_avg":float(cd["soil_moist_root"].mean())  if "soil_moist_root" in cd else None,
        "max_dry_run_fc_avg": float(cd["max_dry_run_fc"].mean())   if "max_dry_run_fc" in cd else None,
        "regions": cd[["region","phase","stress_score","deficit_30d_mm",
                       "soil_moist_root","precip_fc_16d_mm","hot_days_30d"]].to_dict(orient="records")
            if all(c in cd for c in ["region","phase","stress_score"]) else [],
        "phases": cd["phase"].value_counts().to_dict() if "phase" in cd else {},
    }
    return out
