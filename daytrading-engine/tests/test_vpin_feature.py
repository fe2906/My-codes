"""VPIN: bucket lifecycle, BVC, monotonia com toxicidade, multi-ticker."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from data.ingestion.types import Tick, TickType
from features.microstructure import VPIN


def _tick(ticker: str, price: float, size: int, t: int = 0) -> Tick:
    ts = datetime(2026, 5, 4, tzinfo=timezone.utc) + timedelta(seconds=t)
    return Tick(ticker=ticker, ts=ts, tick_type=TickType.TRADE, price=price, size=size)


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        VPIN(bucket_volume=0)
    with pytest.raises(ValueError):
        VPIN(bucket_volume=100, window_buckets=0)
    with pytest.raises(ValueError):
        VPIN(bucket_volume=100, sigma_window=0)


def test_value_none_until_window_full():
    v = VPIN(bucket_volume=10, window_buckets=3, sigma_window=3)
    # Apenas 1 bucket — janela não cheia.
    v.update_tick(_tick("X", 100.0, 10))
    assert v.value("X") is None


def test_buckets_close_at_volume_threshold():
    v = VPIN(bucket_volume=10, window_buckets=2, sigma_window=2)
    # Acumula 10 unidades: bucket fecha exatamente.
    v.update_tick(_tick("X", 100.0, 5))
    v.update_tick(_tick("X", 101.0, 5))   # volume cumulativo = 10 → fecha
    v.update_tick(_tick("X", 102.0, 10))  # outro bucket fecha
    assert v.value("X") is not None      # window cheia (2 buckets)


def test_zero_size_tick_does_not_close_bucket():
    v = VPIN(bucket_volume=10, window_buckets=1, sigma_window=2)
    for _ in range(5):
        v.update_tick(_tick("X", 100.0, 0))   # volume zero
    assert v.value("X") is None


def test_value_in_zero_one_range():
    v = VPIN(bucket_volume=10, window_buckets=3, sigma_window=3)
    prices = [100.0, 100.5, 101.0, 101.5, 102.0, 102.5, 103.0, 103.5, 104.0, 104.5]
    for i, p in enumerate(prices):
        v.update_tick(_tick("X", p, 10, t=i))
    val = v.value("X")
    assert val is not None and 0.0 <= val <= 1.0


def test_directional_flow_with_variance_yields_high_vpin():
    """Fluxo direcional consistente (dp sempre positivo, magnitude varia)
    produz VPIN alto: σ_dp > 0, z >> 0, buy_pct ≈ 1, imbalance ≈ 1."""
    v = VPIN(bucket_volume=10, window_buckets=4, sigma_window=4)
    increments = [1.0, 2.0, 1.5, 2.5, 1.8, 2.2, 1.9, 2.1]
    price = 100.0
    for i, inc in enumerate(increments):
        price += inc
        v.update_tick(_tick("X", price, 10, t=i))
    val = v.value("X")
    assert val is not None
    assert val > 0.4, f"fluxo direcional deveria ter VPIN alto, deu {val}"


def test_small_dp_relative_to_sigma_yields_low_vpin():
    """dp atual pequeno comparado ao σ histórico → z ≈ 0 → imbalance ≈ 0."""
    v = VPIN(bucket_volume=10, window_buckets=2, sigma_window=8)
    # Calibração: σ_dp grande
    p = 100.0
    for i, d in enumerate([10, -8, 9, -7, 8, -6, 7, -5]):
        p += d
        v.update_tick(_tick("X", p, 10, t=i))
    # Agora os 2 buckets que entram na janela têm dp pequeno.
    for i, d in enumerate([0.01, -0.01]):
        p += d
        v.update_tick(_tick("X", p, 10, t=i + 8))
    val = v.value("X")
    assert val is not None and val < 0.05, f"esperado baixo, veio {val}"


def test_multi_ticker_isolation():
    v = VPIN(bucket_volume=10, window_buckets=2, sigma_window=2)
    # 2 buckets em A.
    v.update_tick(_tick("A", 100.0, 10))
    v.update_tick(_tick("A", 101.0, 10))
    # 1 bucket em B (insuficiente).
    v.update_tick(_tick("B", 200.0, 10))
    assert v.value("A") is not None
    assert v.value("B") is None


def test_large_tick_closes_multiple_buckets():
    """Tick com volume = 3*V deve fechar 3 buckets em sequência."""
    v = VPIN(bucket_volume=10, window_buckets=3, sigma_window=3)
    v.update_tick(_tick("X", 100.0, 30))   # 30 unid → 3 buckets fecham juntos
    # Após 3 buckets cheios, window completa.
    assert v.value("X") is not None


def test_reset_clears_state():
    v = VPIN(bucket_volume=10, window_buckets=2, sigma_window=2)
    v.update_tick(_tick("X", 100.0, 10))
    v.update_tick(_tick("X", 101.0, 10))
    assert v.value("X") is not None
    v.reset("X")
    assert v.value("X") is None
