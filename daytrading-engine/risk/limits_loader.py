"""Carrega `config/risk_limits.yaml` em `RiskLimits`. Valores `null` no
yaml viram None (limite desativado)."""
from __future__ import annotations

from pathlib import Path

import yaml

from risk.overlay import RiskLimits

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "risk_limits.yaml"


def load_risk_limits(path: Path | None = None) -> RiskLimits:
    p = Path(path) if path else DEFAULT_PATH
    with p.open(encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}

    vol = cfg.get("volatility_circuit_breaker") or {}
    return RiskLimits(
        aum_brl=float(cfg.get("aum_brl", 100_000.0)),
        margin_usage_max_pct=float(cfg.get("margin_usage_max_pct", 1.0)),
        max_drawdown_daily_pct=_optional_float(cfg.get("max_drawdown_daily_pct")),
        max_position_per_asset=_clean_position_map(cfg.get("max_position_per_asset")),
        max_consecutive_losing_trades=_optional_int(
            cfg.get("max_consecutive_losing_trades")
        ),
        vol_circuit_breaker_window_min=_optional_int(vol.get("vol_window_minutes")),
        vol_circuit_breaker_multiplier=_optional_float(vol.get("vol_multiplier_threshold")),
    )


def _optional_float(v) -> float | None:
    return float(v) if v is not None else None


def _optional_int(v) -> int | None:
    return int(v) if v is not None else None


def _clean_position_map(raw) -> dict[str, int] | None:
    if not raw:
        return None
    cleaned = {k: int(v) for k, v in raw.items() if v is not None}
    return cleaned or None
