"""
Análise aprofundada por país.

Estratégia:
  - USA, India   → driver principal é clima. Foco em estados, fenologia, forecast.
  - Russia, Ukraine → driver principal é GUERRA. Foco em logística, infraestrutura,
                      bans de exportação, área plantada.

Cada deep dive retorna:
  - resumo numérico
  - manchetes GDELT focadas no país
  - veredicto narrativo
"""
from __future__ import annotations
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd

from config import GDELT_DOC_API, CACHE_TTL, political_risk
from modules import weather as wx_mod
from modules.http import get_json


# ----------------------------------------------------------------------------
# Queries GDELT focadas por país
# ----------------------------------------------------------------------------
COUNTRY_QUERIES = {
    "USA":     [
        ('("US wheat" OR "American wheat" OR "Kansas wheat" OR "HRW wheat" OR "winter wheat") '
         '(drought OR crop OR harvest OR yield OR planted) sourcelang:eng', "clima/safra"),
        ('"US wheat" exports sourcelang:eng', "exportação"),
    ],
    "India":   [
        ('("India wheat" OR "Indian wheat" OR "wheat India") '
         '(harvest OR heatwave OR procurement OR yield OR drought) sourcelang:eng', "clima/safra"),
        ('"India wheat" (ban OR export OR procurement OR stocks) sourcelang:eng', "política comercial"),
    ],
    "Russia":  [
        ('"Russian wheat" (export OR shipment OR sanctions OR price OR shipment) sourcelang:eng', "exportação"),
        ('"Black Sea" (corridor OR shipping OR port) (Russia OR Russian) sourcelang:eng', "logística Mar Negro"),
        ('(missile OR drone OR strike) (Russian OR Russia) (port OR grain OR silo OR rail) sourcelang:eng', "ataques infra"),
    ],
    "Ukraine": [
        ('"Ukrainian wheat" (export OR planting OR harvest OR area) sourcelang:eng', "produção/área"),
        ('Ukraine (Odesa OR Mariupol OR Kherson) (port OR grain OR silo OR ship) sourcelang:eng', "portos"),
        ('Ukraine (mine OR mined OR landmine) (field OR farm OR agriculture) sourcelang:eng', "minagem de campos"),
        ('Ukraine wheat (planted area OR sown area OR farmland) sourcelang:eng', "área plantada"),
    ],
}


_last_gdelt = 0.0
def _gdelt(query: str, hours: int = 96) -> dict | None:
    global _last_gdelt
    # Throttle moderado para não bater no 429
    e = time.time() - _last_gdelt
    if e < 1.5: time.sleep(1.5 - e)
    _last_gdelt = time.time()
    params = {
        "query": query, "mode": "ArtList", "format": "json",
        "maxrecords": 50, "timespan": f"{hours}H", "sort": "DateDesc",
    }
    return get_json(GDELT_DOC_API, params=params, ttl=CACHE_TTL["geopolitics"])


def _samples(payload, n=5) -> list[dict]:
    if not payload or "articles" not in payload:
        return []
    out = []
    for a in payload["articles"][:n]:
        out.append({
            "title":  (a.get("title") or "")[:200],
            "url":    a.get("url"),
            "source": a.get("domain"),
            "date":   a.get("seendate"),
        })
    return out


# ----------------------------------------------------------------------------
# Contextos hardcoded — fatos estáveis que mudam pouco mês a mês
# Atualize quando relevante (após eventos significativos)
# ----------------------------------------------------------------------------
CONTEXT_NARRATIVE = {
    "USA": {
        "production_share_pct": 7,
        "export_share_pct":     11,
        "key_classes":          ["HRW (Kansas, Oklahoma, Texas)",
                                 "HRS (Dakota do Norte, Montana)",
                                 "SRW (Ohio, Illinois)",
                                 "SW (Pacific NW)"],
        "context_notes": [
            "HRW (alta proteína) é o gargalo: cinturão tem cíclica de seca em planícies altas.",
            "Plantio de winter wheat em set/out (HRW); colheita jun/jul.",
            "Plantio de spring wheat em abr/mai (HRS); colheita ago/set.",
            "Programa de seguro agrícola amortece decisão de plantar — abandono não cai linearmente com preço."
        ],
    },
    "India": {
        "production_share_pct": 14,
        "export_share_pct":     1.5,
        "key_states":           ["Punjab", "Haryana", "Uttar Pradesh",
                                 "Madhya Pradesh", "Rajasthan", "Bihar"],
        "context_notes": [
            "Trigo de inverno (rabi): plantio out/dez, colheita mar/abr. Sensível a heat waves de março.",
            "Onda de calor em fase de enchimento pode tirar 10-20% do yield em uma semana.",
            "MSP (Minimum Support Price) governamental garante demanda — área plantada é estável.",
            "Bans de exportação são instrumento recorrente (ativo desde 2022).",
            "Estoques do FCI (Food Corporation of India) influenciam decisão de proibir/liberar exportação."
        ],
    },
    "Russia": {
        "production_share_pct": 10,
        "export_share_pct":     25,
        "key_oblasts":          ["Krasnodar", "Rostov", "Stavropol", "Volgograd"],
        "context_notes": [
            "Maior exportador mundial; Mar Negro escoa 75% do volume.",
            "Sanções não impedem exportação de trigo, mas oneram logística/seguros/pagamento.",
            "Imposto flutuante de exportação (export tax) é alavanca interna recorrente.",
            "Clima sul-russo (Krasnodar/Rostov) é volátil — mas inverno suave nos últimos anos.",
            "Não é razoável atribuir movimento de preço ao clima dessas oblasts em ano de guerra."
        ],
    },
    "Ukraine": {
        "production_share_pct": 3.5,
        "export_share_pct":      9,
        "area_planted_change_since_2022": -30,   # %; estimativa pré-relatório oficial
        "context_notes": [
            "Área plantada caiu ~30% desde 2022 (ocupação, deslocamento, campos minados).",
            "Mariupol, Berdyansk capturados — capacidade de embarque reduzida.",
            "Corredor humanitário de grãos foi reativado/quebrado ciclicamente; risco logístico permanente.",
            "Mais de 174 mil km² de farmland contaminado por minas — recuperação leva décadas.",
            "Yield por hectare segue saudável onde planta-se, mas área é o que importa."
        ],
    },
}


# ----------------------------------------------------------------------------
# Deep dive
# ----------------------------------------------------------------------------
def deep_dive(country: str, wx_df: pd.DataFrame, supply_data: dict) -> dict:
    """Combina clima, news country-specific e contexto narrativo."""
    summary = wx_mod.country_climate_summary(wx_df, country)
    pol_risk = political_risk(country)

    # Notícias específicas
    news_buckets = []
    for q, label in COUNTRY_QUERIES.get(country, []):
        payload = _gdelt(q, hours=96)
        n = len(payload.get("articles", [])) if (payload and "articles" in payload) else 0
        news_buckets.append({
            "label":    label,
            "query":    q,
            "n_articles": n,
            "samples":  _samples(payload, n=5),
        })

    # Yield trend desse país (do supply)
    iso = {
        "USA":"USA", "India":"IND", "Russia":"RUS", "Ukraine":"UKR",
        "France":"FRA", "Australia":"AUS", "Canada":"CAN", "Argentina":"ARG",
    }.get(country)
    yield_trend = (supply_data.get("yield_trends") or {}).get(iso) if iso else None

    # Veredicto narrativo
    narrative = _narrative(country, summary, news_buckets, pol_risk)

    return {
        "country":         country,
        "political_risk":  pol_risk,
        "climate_summary": summary,
        "news_buckets":    news_buckets,
        "yield_trend":     yield_trend,
        "context":         CONTEXT_NARRATIVE.get(country, {}),
        "narrative":       narrative,
    }


def _narrative(country: str, climate: dict, news: list, political_risk: int) -> list[str]:
    """Gera bullets concretos com a leitura do país."""
    n = []
    stress = climate.get("stress_weighted")
    fc16   = climate.get("precip_fc_16d_avg")
    sm     = climate.get("soil_moist_root_avg")
    deficit = climate.get("deficit_30d_avg")
    hot    = climate.get("hot_days_30d_avg")

    if country == "USA":
        if stress is not None and stress >= 40:
            n.append(f"Estresse climático médio nas regiões trigueiras: {stress:.0f}/100 (elevado).")
        elif stress is not None and stress >= 25:
            n.append(f"Estresse climático médio: {stress:.0f}/100 (moderado).")
        else:
            n.append(f"Estresse climático médio: {stress:.0f}/100 — clima dentro do padrão.")
        if deficit is not None and deficit < -50:
            n.append(f"Déficit hídrico médio de {deficit:+.0f} mm nos últimos 30 dias — cinturão HRW pressionado.")
        if sm is not None and sm < 0.25:
            n.append(f"Soil moisture root-zone médio {sm:.2f} m³/m³ — limítrofe para enchimento de grão.")
        if fc16 is not None and fc16 < 25:
            n.append(f"Forecast 16 dias prevê apenas {fc16:.0f} mm — sem alívio próximo.")
        elif fc16 is not None and fc16 > 50:
            n.append(f"Forecast 16 dias com {fc16:.0f} mm — alívio à vista.")
        n.append("Plantio do HRW (set/out) e colheita de jun/jul — fase atual altamente sensível para enchimento.")

    elif country == "India":
        if hot is not None and hot >= 10:
            n.append(f"Média de {hot:.0f} dias com Tmax>32°C nos últimos 30 dias — heatwave que afeta enchimento de grão.")
        if stress is not None and stress >= 40:
            n.append(f"Estresse climático médio elevado ({stress:.0f}/100). Punjab/Haryana/UP em colheita.")
        if deficit is not None and deficit < -100:
            n.append(f"Déficit hídrico médio de {deficit:+.0f} mm — extremo para a fase rabi.")
        if sm is not None and sm < 0.20:
            n.append(f"Soil moisture root-zone {sm:.2f} m³/m³ — solos secos comprometem qualidade do grão colhido.")
        n.append("MSP do governo estabiliza decisão de plantio, mas yield real cai com onda de calor.")
        n.append("Histórico recente: ban de exportação de trigo desde maio/2022 segue ativo — Índia não alivia oferta global.")

    elif country == "Russia":
        n.append(f"Risco político {political_risk}/100. Driver dominante: guerra/sanções, não clima.")
        if stress is not None and stress >= 40:
            n.append(f"Clima nas oblasts trigueiras com estresse {stress:.0f}/100 — agrava, mas não é o motor.")
        else:
            n.append(f"Clima nas oblasts trigueiras com estresse {stress:.0f}/100 — sem stress climático adicional.")
        n.append("Maior exportador (25% do volume mundial): qualquer disrupção logística no Mar Negro tira 5-10 Mt/mês do balanço global.")
        n.append("Export tax variável é alavanca que o Kremlin usa para conter inflação interna — pode subir sem aviso.")
        n.append("Watchlist: ataques a portos de exportação (Novorossiysk, Taman), seguros marítimos, ruptura do corredor.")

    elif country == "Ukraine":
        n.append(f"Risco político {political_risk}/100 — máximo da matriz. Driver dominante: guerra.")
        n.append("Área plantada estimada em ~30% abaixo do pré-guerra. Fator estrutural, não cíclico.")
        n.append("Mais de 174 mil km² de campos minados — recuperação é tarefa de gerações.")
        n.append("Capacidade de exportação depende de corredor Mar Negro reativo e de rotas Danúbio/oeste mais caras.")
        n.append("Yield por hectare segue normal onde planta-se — o problema é a base de área.")
        if stress is not None:
            n.append(f"Clima ({stress:.0f}/100) é informação secundária aqui — não move a tese.")

    return n


def run_all(wx_df: pd.DataFrame, supply_data: dict,
            countries: tuple = ("USA","India","Russia","Ukraine")) -> dict:
    return {c: deep_dive(c, wx_df, supply_data) for c in countries}
