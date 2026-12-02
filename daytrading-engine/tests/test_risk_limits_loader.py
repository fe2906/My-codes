"""Loader de risk_limits.yaml: nulls → None, types corretos."""
from __future__ import annotations

import textwrap

import pytest

yaml = pytest.importorskip("yaml")

from risk.limits_loader import load_risk_limits


def _write(tmp_path, body: str):
    p = tmp_path / "risk_limits.yaml"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return p


def test_default_yaml_loads():
    """O risk_limits.yaml default no repo carrega sem erro."""
    out = load_risk_limits()
    assert out.aum_brl > 0           # valor exato do yaml pode mudar
    assert 0 < out.margin_usage_max_pct <= 1
    # Limites podem ser None (placeholder) ou positivos (configurados).
    assert out.max_drawdown_daily_pct is None or out.max_drawdown_daily_pct > 0
    assert (out.max_consecutive_losing_trades is None
            or out.max_consecutive_losing_trades > 0)
    assert (out.vol_circuit_breaker_window_min is None
            or out.vol_circuit_breaker_window_min > 0)
    assert (out.vol_circuit_breaker_multiplier is None
            or out.vol_circuit_breaker_multiplier > 0)


def test_explicit_values(tmp_path):
    p = _write(tmp_path, """
        aum_brl: 200000.0
        margin_usage_max_pct: 0.4
        no_overnight_positions: true
        flatten_at_eod: true
        max_drawdown_daily_pct: 0.025
        max_position_per_asset:
          "WDOA Curncy": 30
          "XBA Index": null
        max_consecutive_losing_trades: 5
        volatility_circuit_breaker:
          vol_window_minutes: 5
          vol_multiplier_threshold: 3.0
    """)
    out = load_risk_limits(p)
    assert out.aum_brl == 200_000.0
    assert out.margin_usage_max_pct == 0.4
    assert out.max_drawdown_daily_pct == 0.025
    # Posição com null deve ser dropada do dict.
    assert out.max_position_per_asset == {"WDOA Curncy": 30}
    assert out.max_consecutive_losing_trades == 5
    assert out.vol_circuit_breaker_window_min == 5
    assert out.vol_circuit_breaker_multiplier == 3.0


def test_empty_position_map_becomes_none(tmp_path):
    p = _write(tmp_path, """
        aum_brl: 100000.0
        max_position_per_asset:
          "X": null
          "Y": null
    """)
    out = load_risk_limits(p)
    assert out.max_position_per_asset is None
