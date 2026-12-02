"""
Configuração central do monitor de trigo.
Define regiões produtoras, contratos futuros e endpoints.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
import os

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
REPORT_DIR = ROOT / "reports"
DATA_DIR.mkdir(exist_ok=True)
REPORT_DIR.mkdir(exist_ok=True)

# -----------------------------------------------------------------------------
# Contratos futuros de trigo
# -----------------------------------------------------------------------------
FUTURES = {
    "CBOT_W":  {"yahoo": "ZW=F", "desc": "CBOT SRW Wheat (Chicago)",  "unit": "cents/bu", "tick": 0.25,
                "sane_range": (200, 1500)},
    "KC_HRW":  {"yahoo": "KE=F", "desc": "KC HRW Wheat (Kansas City)", "unit": "cents/bu", "tick": 0.25,
                "sane_range": (200, 1500)},
    # Bloomberg-only: Yahoo não tem cobertura confiável dos dois abaixo
    "MATIF":   {"yahoo": None,   "desc": "Euronext Milling Wheat (Paris)", "unit": "EUR/t", "tick": 0.25,
                "sane_range": (100, 600)},
    "MGEX_HRS":{"yahoo": None,   "desc": "MGEX HRS Wheat (Minneapolis)", "unit": "cents/bu", "tick": 0.25,
                "sane_range": (200, 1500)},
}

# Conversões úteis
BUSHEL_TO_TON_WHEAT = 0.0272155  # 1 bushel de trigo = 27.2155 kg
USD_CENTS_PER_BU_TO_USD_PER_TON = lambda c: (c / 100.0) / BUSHEL_TO_TON_WHEAT

# -----------------------------------------------------------------------------
# Regiões produtoras com coordenadas representativas
# Lat/Lon escolhidas no centro do cinturão triticultor de cada estado/oblast
# Pesos refletem ~% da produção mundial (ref. USDA/FAO histórico)
# -----------------------------------------------------------------------------
@dataclass
class Region:
    name: str
    country: str
    lat: float
    lon: float
    weight: float            # peso na produção global (%)
    crop_calendar: str       # "winter" ou "spring"
    sow_months: tuple        # meses típicos de plantio
    harvest_months: tuple    # meses típicos de colheita

REGIONS: list[Region] = [
    # China — maior produtor mundial (~17%)
    Region("Henan",          "China",   34.0, 113.5, 6.0, "winter", (10,11),    (5,6)),
    Region("Shandong",       "China",   36.6, 117.0, 4.5, "winter", (10,),      (6,)),
    Region("Hebei",          "China",   38.0, 114.5, 2.5, "winter", (10,),      (6,)),
    # Índia (~14%)
    Region("Punjab",         "India",   30.9,  75.8, 5.5, "winter", (11,12),    (4,5)),
    Region("UttarPradesh",   "India",   26.8,  80.9, 4.0, "winter", (11,12),    (4,5)),
    Region("Haryana",        "India",   29.0,  76.5, 2.0, "winter", (11,12),    (4,5)),
    # Rússia (~10%) — atenção à zona Sul (Krasnodar/Rostov/Stavropol)
    Region("Krasnodar",      "Russia",  45.0,  39.0, 3.5, "winter", (9,10),     (7,8)),
    Region("Rostov",         "Russia",  47.2,  39.7, 3.0, "winter", (9,10),     (7,8)),
    Region("Stavropol",      "Russia",  45.0,  41.9, 2.0, "winter", (9,10),     (7,8)),
    Region("Volgograd",      "Russia",  48.7,  44.5, 1.5, "winter", (9,10),     (7,8)),
    # EUA (~7%)
    Region("Kansas_HRW",     "USA",     38.5,-98.0, 2.5, "winter", (9,10),     (6,7)),
    Region("NorthDakota_HRS","USA",     47.5,-100.0,1.5, "spring", (4,5),       (8,9)),
    Region("Oklahoma_HRW",   "USA",     35.5,-97.5, 0.8, "winter", (9,10),     (6,7)),
    Region("Texas_HRW",      "USA",     34.5,-101.5,0.6, "winter", (9,10),     (5,6)),
    Region("WashingtonSW",   "USA",     46.7,-118.0,0.6, "winter", (9,10),     (7,8)),
    # Canadá (~5%)
    Region("Saskatchewan",   "Canada",  51.0,-105.0, 3.5, "spring", (4,5),      (8,9)),
    Region("Alberta",        "Canada",  52.0,-113.0, 1.8, "spring", (4,5),      (8,9)),
    # UE (~17%): França + Alemanha são os pesos pesados
    Region("Champagne_FR",   "France",  49.0,   4.0, 2.5, "winter", (10,11),    (7,8)),
    Region("Picardie_FR",    "France",  49.8,   2.5, 2.0, "winter", (10,11),    (7,8)),
    Region("Bavaria_DE",     "Germany", 48.8,  11.5, 1.5, "winter", (9,10),     (7,8)),
    Region("Lower_Saxony_DE","Germany", 52.5,   9.5, 1.5, "winter", (9,10),     (7,8)),
    # Ucrânia (~3-4%, alto risco geopolítico)
    Region("Odesa",          "Ukraine", 46.5,  30.7, 1.2, "winter", (9,10),     (7,8)),
    Region("Kyiv_oblast",    "Ukraine", 50.0,  30.5, 1.0, "winter", (9,10),     (7,8)),
    Region("Kharkiv",        "Ukraine", 49.9,  36.2, 0.8, "winter", (9,10),     (7,8)),
    # Austrália (~4%)
    Region("WesternAustralia","Australia",-31.0, 117.0, 2.0, "winter", (5,6),   (11,12)),
    Region("NewSouthWales",  "Australia",-33.0, 147.0, 1.2, "winter", (5,6),    (11,12)),
    # Argentina (~2%)
    Region("BuenosAires",    "Argentina",-36.0, -60.0, 1.5, "winter", (6,7),    (12,1)),
    Region("Cordoba",        "Argentina",-32.0, -64.0, 0.7, "winter", (6,7),    (12,1)),
]

# -----------------------------------------------------------------------------
# Risco político/geopolítico por país (0=sem risco, 100=guerra ativa)
# Atualizado manualmente conforme situação muda.
# Fonte: análise própria baseada em sanções, conflito, restrições de export
# -----------------------------------------------------------------------------
POLITICAL_RISK_BY_COUNTRY = {
    "Ukraine":     90,   # guerra ativa, lavouras minadas, infra de exportação atacada
    "Russia":      55,   # sanções, friction logística, mas produção e exportação seguem
    "Belarus":     45,   # sanções, isolamento
    "Kazakhstan":  20,   # transit Rússia/China, diplomacia complexa
    "Iran":        30,
    "Turkey":      15,   # importador-chave, frequente alavanca diplomática
    "Egypt":       20,   # importador-chave dependente de subsídio cambial
    "India":       15,   # bans de exportação recorrentes
    "China":       12,
    "Argentina":   18,   # intervenção cambial/retenciones
    "EU":           5,
    "France":       5,
    "Germany":      5,
    "USA":          5,
    "Canada":       5,
    "Australia":    5,
}

def political_risk(country: str) -> int:
    return POLITICAL_RISK_BY_COUNTRY.get(country, 10)


# Países onde o driver dominante de risco NÃO é clima — excluídos do agregado
# climático global para não diluir o sinal de seca real.
WAR_AFFECTED_COUNTRIES = {"Ukraine", "Russia"}


# -----------------------------------------------------------------------------
# APIs externas (chaves opcionais via env)
# -----------------------------------------------------------------------------
OPEN_METEO_BASE      = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_ARCHIVE   = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_SOIL      = "https://climate-api.open-meteo.com/v1/climate"
NASA_POWER_BASE      = "https://power.larc.nasa.gov/api/temporal/daily/point"
GDELT_DOC_API        = "https://api.gdeltproject.org/api/v2/doc/doc"
WORLD_BANK_API       = "https://api.worldbank.org/v2"
USDA_NASS_KEY        = os.getenv("USDA_NASS_KEY", "")          # opcional
USDA_NASS_BASE       = "https://quickstats.nass.usda.gov/api/api_GET"
NEWSAPI_KEY          = os.getenv("NEWSAPI_KEY", "")            # opcional

# Limites de cache (segundos)
CACHE_TTL = {
    "prices": 60 * 15,       # 15 min
    "weather_forecast": 60 * 60 * 6,
    "weather_archive": 60 * 60 * 24,
    "geopolitics": 60 * 60 * 3,
    "supply": 60 * 60 * 24,
}

REQUEST_TIMEOUT = 30
# Sem e-mail no User-Agent: as APIs públicas usadas aqui não exigem contato
USER_AGENT_PUBLICO = "WheatMonitor/2.0"
USER_AGENT = USER_AGENT_PUBLICO
