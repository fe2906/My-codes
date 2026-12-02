"""Carregamento tipado de config/instruments.yaml.

Cada instrumento referencia um `market` (B3, XNAS) cujo timezone, currency
e calendário ficam em config/markets.yaml — não duplicar aqui.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).resolve().parent / "instruments.yaml"


@dataclass(frozen=True)
class InstrumentSpec:
    bbg_ticker: str
    contract_code_prefix: str
    market: str                       # MarketSpec.code (B3, XNAS, ...)
    point_value: float                # valor monetário por ponto (currency do market)
    tick_size_points: float
    margin_pct_daytrade: float
    flatten_before_close_min: int
    # Override do default_fee_model do mercado. None = usa o default.
    fee_model_config: dict | None = None


def load_instruments(path: Path | None = None) -> dict[str, InstrumentSpec]:
    p = Path(path) if path else DEFAULT_PATH
    with p.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    out: dict[str, InstrumentSpec] = {}
    for _name, cfg in raw.items():
        spec = InstrumentSpec(
            bbg_ticker=cfg["bbg_ticker"],
            contract_code_prefix=cfg["contract_code_prefix"],
            market=cfg["market"],
            point_value=float(cfg["point_value"]),
            tick_size_points=float(cfg["tick_size_points"]),
            margin_pct_daytrade=float(cfg["margin_pct_daytrade"]),
            flatten_before_close_min=int(cfg["flatten_before_close_min"]),
            fee_model_config=cfg.get("fee_model"),
        )
        out[spec.bbg_ticker] = spec
    return out


@lru_cache(maxsize=1)
def default_instruments() -> dict[str, InstrumentSpec]:
    return load_instruments()
