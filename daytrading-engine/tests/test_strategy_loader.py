"""Loader de estratégias: lê yaml, instancia uma estratégia por ticker."""
from __future__ import annotations

import textwrap

import pytest

from strategies.loader import load_strategies
from strategies.ob_imbalance import OrderBookImbalanceStrategy


def _write_yaml(tmp_path, body: str):
    p = tmp_path / "strategies.yaml"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return p


def test_default_yaml_loads_ob_imbalance_for_each_ticker():
    out = load_strategies()
    obi_instances = [s for s in out if isinstance(s, OrderBookImbalanceStrategy)]
    tickers = sorted(s.target_ticker for s in obi_instances)
    assert tickers == ["WDOA Curncy", "XBA Index"]


def test_disabled_strategy_is_skipped(tmp_path):
    p = _write_yaml(tmp_path, """
        ob_imbalance_v1:
          enabled: false
          tickers: ["WDOA Curncy"]
          obi_long_threshold: 0.20
          obi_short_threshold: 0.20
          flat_band: 0.05
          vpin_max_threshold: 0.30
          vpin_bucket_volume: 1000
          vpin_window_buckets: 50
          vpin_sigma_window: 50
          obi_ema_alpha: 0.30
    """)
    assert load_strategies(p) == []


def test_unknown_strategy_raises(tmp_path):
    p = _write_yaml(tmp_path, """
        bogus_strategy:
          enabled: true
          tickers: ["WDOA Curncy"]
    """)
    with pytest.raises(ValueError):
        load_strategies(p)


def test_instance_id_includes_ticker_prefix(tmp_path):
    p = _write_yaml(tmp_path, """
        ob_imbalance_v1:
          enabled: true
          tickers: ["WDOA Curncy", "XBA Index"]
          obi_long_threshold: 0.20
          obi_short_threshold: 0.20
          flat_band: 0.05
          vpin_max_threshold: 0.30
          vpin_bucket_volume: 1000
          vpin_window_buckets: 50
          vpin_sigma_window: 50
          obi_ema_alpha: 0.30
    """)
    out = load_strategies(p)
    ids = sorted(s.id for s in out)
    assert ids == ["ob_imbalance_v1__WDOA", "ob_imbalance_v1__XBA"]


def test_one_instance_per_ticker(tmp_path):
    p = _write_yaml(tmp_path, """
        ob_imbalance_v1:
          enabled: true
          tickers: ["WDOA Curncy", "XBA Index", "PETR4 BS Equity"]
          obi_long_threshold: 0.20
          obi_short_threshold: 0.20
          flat_band: 0.05
          vpin_max_threshold: 0.30
          vpin_bucket_volume: 1000
          vpin_window_buckets: 50
          vpin_sigma_window: 50
          obi_ema_alpha: 0.30
    """)
    out = load_strategies(p)
    assert len(out) == 3
