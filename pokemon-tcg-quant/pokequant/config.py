# -*- coding: utf-8 -*-
"""
Configuracao central do PokemonTCG_Quant.

Filosofia (alinhada ao perfil de risco do usuario): NADA de trava paternalista.
Tudo que custa dinheiro ou tem risco de ToS fica DESLIGADO por padrao e e ligado
explicitamente aqui ou por variavel de ambiente. Os pesos do modelo de fatores
sao 100% visiveis e ajustaveis - o ranking e uma pontuacao auditavel, nao uma
"previsao magica" de preco.
"""

from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------- #
# Caminhos
# --------------------------------------------------------------------------- #
# NAO usar .resolve() aqui: em drive de rede mapeado (L: -> \\SERVIDOR\SHARE$),
# resolve() expande para o UNC do admin-share, que pode perder autenticacao e
# quebrar o acesso. os.path.abspath mantem a letra do drive mapeado (estavel).
BASE_DIR = Path(os.path.abspath(__file__)).parent.parent   # ...\PokemonTCG_Quant
DATA_DIR = BASE_DIR / "data"
REPORT_DIR = BASE_DIR / "reports"
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "pokequant.db"

for _d in (DATA_DIR, REPORT_DIR, CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _load_dotenv() -> None:
    """Carrega BASE_DIR/.env no ambiente (sem sobrescrever vars ja definidas).
    Assim tanto a tarefa agendada quanto a execucao manual leem as chaves."""
    envf = BASE_DIR / ".env"
    if not envf.exists():
        return
    for line in envf.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()


def _env_flag(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on", "sim")


# --------------------------------------------------------------------------- #
# Fontes de dados (tiers)
# --------------------------------------------------------------------------- #
# Categoria do Pokemon no catalogo TCGplayer (usado pelo tcgcsv). Verificado = 3.
TCGCSV_POKEMON_CATEGORY_ID = 3
TCGCSV_BASE = "https://tcgcsv.com/tcgplayer"
TCGCSV_ARCHIVE = "https://tcgcsv.com/archive/tcgplayer"
# Data mais antiga do arquivo historico do tcgcsv (nao existe nada antes disso).
TCGCSV_ARCHIVE_START = "2024-02-08"

# ---- Tier GRATIS: pokemontcg.io (enriquecimento opcional: Cardmarket EUR) ----
ENABLE_POKEMONTCG_IO = _env_flag("PQ_ENABLE_POKEMONTCG_IO", False)
POKEMONTCG_API_KEY = os.environ.get("POKEMONTCG_API_KEY", "").strip()  # opcional/gratis
POKEMONTCG_BASE = "https://api.pokemontcg.io/v2"

# ---- Tier PAGO (~US$9,99/mes): PokemonPriceTracker (graded PSA + liquidez eBay) ----
# Ligue definindo a env var PPT_API_KEY (assine em pokemonpricetracker.com).
PPT_API_KEY = os.environ.get("PPT_API_KEY", "").strip()
ENABLE_PPT = bool(PPT_API_KEY) and _env_flag("PQ_ENABLE_PPT", True)
PPT_BASE = "https://www.pokemonpricetracker.com/api/v2"
# Credito e limitado (20k/dia, 60 req/min). Nao cobrimos as 14k cartas: miramos
# so os candidatos melhores (uniao dos top-N por horizonte da 1a passada gratis).
PPT_CANDIDATE_PER_HORIZON = int(os.environ.get("PQ_PPT_CANDIDATES", "150"))
PPT_MAX_CARDS = int(os.environ.get("PQ_PPT_MAX_CARDS", "400"))
PPT_REQUEST_SLEEP = 1.1     # >=1s p/ respeitar 60 req/min do PPT

# ---- Tier POPULACAO PSA (risco de ToS / custo): Apify scraper --------------- #
# DESLIGADO por padrao. Ler o aviso no README antes de ligar. Precisa APIFY_TOKEN.
APIFY_TOKEN = os.environ.get("APIFY_TOKEN", "").strip()
ENABLE_PSA_POPULATION = bool(APIFY_TOKEN) and _env_flag("PQ_ENABLE_PSA_POP", False)
APIFY_PSA_ACTOR = "lulzasaur~psa-pop-scraper"

# Header de navegador (a API pokemontcg.io/tcgcsv fica atras de Cloudflare e
# bloqueia User-Agent generico com 403).
HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 PokemonTCG_Quant/1.0"
    ),
    "Accept": "application/json",
}
REQUEST_SLEEP = 0.25       # pausa entre requests (cortesia p/ tcgcsv/pokemontcg)
REQUEST_TIMEOUT = 30
REQUEST_RETRIES = 3

# Cambio para exibir valores tambem em BRL (ajuste manual; TCGplayer e USD).
USD_BRL = float(os.environ.get("PQ_USD_BRL", "5.40"))

# --------------------------------------------------------------------------- #
# Arbitragem geografica: comprar na LigaPokemon (BR) e revender na California.
# Scraper roda na SUA maquina (IP BR; a Liga bloqueia acesso estrangeiro).
# --------------------------------------------------------------------------- #
LIGA_BASE = "https://www.ligapokemon.com.br"
LIGA_SPREAD_MIN = float(os.environ.get("PQ_LIGA_SPREAD_MIN", "0.30"))  # >=30% mais barato
CA_DEALER_DISCOUNT = float(os.environ.get("PQ_CA_DISCOUNT", "0.20"))   # desagio do lojista
LIGA_MAX_CARDS = int(os.environ.get("PQ_LIGA_MAX_CARDS", "60"))        # candidatas p/ scan
LIGA_REQUEST_SLEEP = 2.0        # pausa entre cartas (cortesia)
LIGA_PRICE_MIN_USD = 15.0       # so cartas com valor de revenda (liquidez la fora)
LIGA_PRICE_MAX_USD = 600.0

# --------------------------------------------------------------------------- #
# Filtros do universo (remove "bulk" que so vira ruido)
# --------------------------------------------------------------------------- #
MIN_MARKET_PRICE_USD = 2.0     # cartas abaixo disso = bulk, fora do ranking
MIN_PRICE_OBSERVATIONS = 6     # minimo de pontos historicos p/ calcular tendencia
TOP_N_PER_HORIZON = 25         # tamanho de cada tabela no relatorio

# --------------------------------------------------------------------------- #
# Janelas de analise (em dias)
# --------------------------------------------------------------------------- #
WINDOWS = {"1m": 30, "3m": 90, "6m": 182, "12m": 365, "24m": 730}

# --------------------------------------------------------------------------- #
# Mapa de raridade -> tier ordinal (0 = bulk, 10 = chase absoluto)
# Casamento por palavra-chave: pega o MAIOR match encontrado na string.
# Strings de raridade do TCGplayer variam muito entre eras/coleccoes.
# --------------------------------------------------------------------------- #
RARITY_KEYWORDS = [
    # (palavra-chave em minusculo, tier)
    ("special illustration rare", 9),
    ("illustration rare", 8),
    ("hyper rare", 9),
    ("rainbow rare", 9),
    ("secret rare", 9),
    ("secret", 8),
    ("gold", 8),
    ("special", 8),
    ("ultra rare", 7),
    ("double rare", 6),
    ("triple rare", 7),
    ("shiny rare", 7),
    ("shiny", 6),
    ("amazing rare", 7),
    ("radiant rare", 7),
    ("radiant", 7),
    ("full art", 7),
    ("alt art", 8),
    ("alternate art", 8),
    ("prime", 6),
    ("legend", 7),
    ("break", 5),
    ("prism star", 6),
    ("ace spec", 6),
    ("vmax", 6),
    ("vstar", 6),
    ("v ", 5),
    ("gx", 5),
    ("ex", 5),
    ("holo rare", 4),
    ("rare holo", 4),
    ("holo", 4),
    ("promo", 4),
    ("rare", 3),
    ("uncommon", 1),
    ("common", 0),
]
DEFAULT_RARITY_TIER = 3

# --------------------------------------------------------------------------- #
# Personagens "chase" (forca de IP). Peso multiplicativo no score de escassez.
# Casamento por substring no nome da carta (minusculo).
# --------------------------------------------------------------------------- #
CHASE_CHARACTERS = {
    "charizard": 1.00,
    "pikachu": 0.85,
    "lugia": 0.70,
    "mewtwo": 0.70,
    "mew": 0.65,
    "rayquaza": 0.70,
    "umbreon": 0.75,
    "espeon": 0.55,
    "gengar": 0.60,
    "eevee": 0.55,
    "blastoise": 0.55,
    "venusaur": 0.45,
    "gyarados": 0.50,
    "dragonite": 0.55,
    "snorlax": 0.50,
    "gardevoir": 0.55,
    "lucario": 0.55,
    "greninja": 0.55,
    "sylveon": 0.55,
    "tyranitar": 0.45,
    "gholdengo": 0.40,
    "arceus": 0.45,
    "giratina": 0.50,
    "dialga": 0.40,
    "palkia": 0.40,
}

# --------------------------------------------------------------------------- #
# Eras (por ano de lancamento do set) -> premio de vintage p/ longo prazo
# --------------------------------------------------------------------------- #
def era_of_year(year: int | None) -> str:
    if year is None:
        return "unknown"
    if year <= 2003:
        return "vintage"      # WOTC / e-Card
    if year <= 2010:
        return "classic"      # DP / Platinum / HGSS
    if year <= 2019:
        return "modern"       # BW / XY / SM
    return "current"          # SWSH / SV em diante


ERA_LONGTERM_PREMIUM = {
    "vintage": 1.00,
    "classic": 0.60,
    "modern": 0.30,
    "current": 0.15,
    "unknown": 0.20,
}

# --------------------------------------------------------------------------- #
# PESOS DO MODELO DE FATORES (por horizonte). Somatorio nao precisa ser 1;
# os fatores sao z-scores winsorizados, entao o peso e a importancia relativa.
# Ajuste a vontade - o relatorio mostra o breakdown de cada subscore.
#
# Fatores disponiveis:
#   mom_1m, mom_3m, mom_6m, mom_12m   -> momentum (retorno log na janela)
#   trend_slope, trend_r2            -> forca/limpeza do regime de tendencia
#   vol_penalty                      -> penaliza volatilidade (sinal negativo)
#   drawdown_penalty                 -> penaliza estar longe da max (negativo)
#   scarcity                         -> escassez (idade+tamanho set+raridade+pop)
#   vintage                          -> premio de era
#   rarity                           -> tier de raridade
#   chase                            -> forca de personagem/IP
#   liquidity                        -> liquidez (volume eBay se houver, senao proxy)
#   grade_premium                    -> premio PSA10/raw (so com tier pago)
#   grade_spread                     -> spread PSA10/PSA9 = upside de gradacao (pago)
#   pop_scarcity                     -> escassez por populacao PSA baixa (opt-in)
# --------------------------------------------------------------------------- #
# NB: mercado ILIQUIDO -> janelas curtas (1m/3m) sao ruido. O momentum de LONGO
# prazo (12m/24m/periodo-cheio + trend_slope) domina em todos os horizontes; o
# curto so usa janelas curtas para "timing", ancorado na tendencia longa.
SCORING_WEIGHTS = {
    "long": {          # 5 anos: escassez + retorno de LONGO prazo (24m/cheio)
        "scarcity": 2.2,
        "vintage": 1.8,
        "rarity": 1.0,
        "chase": 1.4,
        "pop_scarcity": 1.5,
        "grade_premium": 0.8,
        "liquidity": 0.8,
        "mom_full": 1.1,       # retorno do periodo cheio (maior janela)
        "mom_24m": 1.0,
        "mom_12m": 0.7,
        "trend_slope": 0.6,
        "vol_penalty": 0.3,
    },
    "medium": {        # 6-18m: tendencia longa + 12m/6m (nao 3m)
        "mom_24m": 0.8,
        "mom_12m": 1.3,
        "mom_6m": 1.0,
        "trend_slope": 1.1,
        "trend_r2": 0.8,
        "scarcity": 1.0,
        "rarity": 0.6,
        "chase": 0.8,
        "liquidity": 1.0,
        "grade_spread": 0.6,
        "drawdown_penalty": 0.5,
        "vol_penalty": 0.4,
    },
    "short": {         # 1-3m timing, ANCORADO na tendencia longa (nao ruido puro)
        "mom_1m": 1.3,
        "mom_3m": 1.1,
        "mom_12m": 0.7,        # ancora de longo prazo
        "trend_slope": 1.2,
        "trend_r2": 0.6,
        "liquidity": 1.4,
        "drawdown_penalty": 0.6,
        "vol_penalty": 0.6,
        "chase": 0.4,
    },
}

# Winsorizacao dos fatores (percentis) antes do z-score, p/ conter outliers.
WINSOR_LIMITS = (0.02, 0.98)
