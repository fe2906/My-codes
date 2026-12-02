"""Configuração central do scanner.

Valores conservadores por padrão. Override via variável de ambiente
(prefixo POLYARB_) ou passando um Settings custom.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw else default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    """Parâmetros do scan.

    Notas de modelagem (relevantes p/ risco):
    - Hoje a Polymarket cobra ~0 de fee de trading; o custo real é spread/slippage
      (já capturado ao andar o book) + gas na Polygon + travamento de capital até
      a resolução. Por isso `taker_fee` default 0 e o ROI é anualizado no scoring.
    - `min_liquidity` filtra mercados rasos onde o "lucro" some na primeira ordem.
    """

    # Filtros de universo
    min_liquidity: float = _env_float("POLYARB_MIN_LIQUIDITY", 5_000.0)
    min_volume: float = _env_float("POLYARB_MIN_VOLUME", 10_000.0)
    max_days_to_resolution: int = _env_int("POLYARB_MAX_DAYS", 365)

    # Custos
    taker_fee: float = _env_float("POLYARB_TAKER_FEE", 0.0)  # fração do nocional
    gas_cost_usd: float = _env_float("POLYARB_GAS_USD", 0.05)  # estimativa por perna

    # Arbitragem estrutural
    min_arb_edge: float = _env_float("POLYARB_MIN_ARB_EDGE", 0.005)  # 0.5% após custos
    max_basket_notional: float = _env_float("POLYARB_MAX_NOTIONAL", 5_000.0)

    # Fair value
    min_value_edge: float = _env_float("POLYARB_MIN_VALUE_EDGE", 0.05)  # 5pp
    bankroll_usd: float = _env_float("POLYARB_BANKROLL_USD", 10_000.0)
    kelly_fraction_cap: float = _env_float("POLYARB_KELLY_CAP", 0.25)  # Kelly fracionário

    # Relatório
    top_n: int = _env_int("POLYARB_TOP_N", 10)

    # Rede
    http_timeout: float = _env_float("POLYARB_HTTP_TIMEOUT", 20.0)
    max_concurrency: int = _env_int("POLYARB_MAX_CONCURRENCY", 8)


DEFAULT_SETTINGS = Settings()
