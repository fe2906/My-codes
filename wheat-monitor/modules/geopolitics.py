"""
Sinais geopolíticos relevantes para trigo.
Fonte primária: GDELT Doc API (gratuita, sem chave). Buscamos eventos de:
  - Conflito / embargo / sanção sobre exportadores principais
  - Restrição de exportação (export ban, quota, tax)
  - Rota Mar Negro / Corredor / Bósforo / Suez
  - Subsídio / programa de compra
  - Logística (ferrovia, porto, greve)
Calculamos um índice 0-100 de risco geopolítico ponderado por participação no
mercado exportador.
"""
from __future__ import annotations
import datetime as dt
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd

from config import GDELT_DOC_API, CACHE_TTL
from modules.http import get_json

# GDELT é generoso mas pune bursts. 1.5s entre requests evita 429.
_GDELT_INTERVAL = 1.5
_last_gdelt_call = 0.0


# Participação histórica nas exportações globais de trigo (%)
EXPORTER_WEIGHTS = {
    "Russia":    25.0,
    "EU":        16.0,
    "Australia": 11.0,
    "USA":       11.0,
    "Canada":    11.0,
    "Ukraine":   9.0,
    "Argentina": 5.5,
    "Kazakhstan":3.5,
    "Turkey":    2.5,
    "India":     1.5,
}

# Termos de busca por categoria de risco.
# GDELT só aceita parênteses ao redor de listas OR. AND fica implícito por espaço.
# Filtro sourcelang:eng vai como flag separada no final.
RISK_QUERIES = {
    "export_ban":   '("export ban" OR "export tax" OR "export quota") wheat sourcelang:eng',
    "black_sea":    '("Black Sea" OR Bosphorus OR "grain corridor" OR Odesa) wheat sourcelang:eng',
    "conflict":     '(missile OR drone OR sanction OR embargo) wheat (port OR terminal OR silo) sourcelang:eng',
    "drought":      '(drought OR heatwave OR "crop failure") wheat sourcelang:eng',
    "production":   '("wheat production" OR "wheat harvest" OR "wheat yield" OR "wheat planting") sourcelang:eng',
    "logistics":    '("port strike" OR "rail strike" OR "shipping disruption") (wheat OR grain) sourcelang:eng',
}


def gdelt_search(query: str, hours: int = 72, maxrecs: int = 75) -> dict | None:
    global _last_gdelt_call
    # Throttle entre chamadas
    elapsed = time.time() - _last_gdelt_call
    if elapsed < _GDELT_INTERVAL:
        time.sleep(_GDELT_INTERVAL - elapsed)
    _last_gdelt_call = time.time()

    params = {
        "query":     query,
        "mode":      "ArtList",
        "format":    "json",
        "maxrecords": maxrecs,
        "timespan":  f"{hours}H",
        "sort":      "DateDesc",
    }
    return get_json(GDELT_DOC_API, params=params, ttl=CACHE_TTL["geopolitics"])


def _tone_of(article: dict) -> float | None:
    """Heurística de tom por palavras-chave no título (GDELT ArtList não traz tone)."""
    title = (article.get("title") or "").lower()
    negs = ["ban", "halt", "stop", "attack", "strike", "embargo", "drought",
            "fail", "loss", "fire", "shortage", "crisis", "deficit", "damage",
            "destroy", "decline", "fall", "drop", "warn", "threat"]
    poss = ["surplus", "record", "improve", "recover", "good", "ease",
            "boost", "rise", "increase", "rally", "strong", "high"]
    score = -sum(t in title for t in negs) + sum(t in title for t in poss)
    return float(score)


def category_signal(name: str, query: str, hours: int = 72) -> dict:
    payload = gdelt_search(query, hours=hours)
    if not payload or "articles" not in payload:
        return {"category": name, "n_articles": 0, "avg_tone": None, "samples": []}
    arts = payload["articles"][:50]
    tones = [t for t in (_tone_of(a) for a in arts) if t is not None]
    samples = []
    for a in arts[:6]:
        samples.append({
            "title":  a.get("title", "")[:200],
            "url":    a.get("url"),
            "date":   a.get("seendate") or a.get("date"),
            "source": a.get("domain"),
        })
    return {
        "category":     name,
        "n_articles":   len(arts),
        "avg_tone":     round(sum(tones) / len(tones), 2) if tones else None,
        "samples":      samples,
    }


def scan_signals(hours: int = 72) -> list[dict]:
    out = []
    for name, q in RISK_QUERIES.items():
        out.append(category_signal(name, q, hours=hours))
    return out


def risk_index(signals: list[dict]) -> dict:
    """Combina volume e tom em um índice 0-100. Cada categoria contribui com peso próprio."""
    weights = {
        "export_ban":   25,
        "black_sea":    25,
        "conflict":     20,
        "drought":      10,
        "logistics":    10,
        "production":   10,
    }
    score = 0
    breakdown = {}
    for s in signals:
        w = weights.get(s["category"], 5)
        n = s["n_articles"] or 0
        tone = s["avg_tone"] or 0
        # Volume normalizado (75 = saturação) + ponderação por tom negativo
        vol_pts = min(n / 75, 1.0) * w
        tone_pen = max(-tone, 0) / 5  # tom negativo de -5 já satura
        cat_score = vol_pts * (1 + min(tone_pen, 1.0))
        breakdown[s["category"]] = round(cat_score, 1)
        score += cat_score
    return {
        "score":     round(min(score, 100), 1),
        "breakdown": breakdown,
    }
