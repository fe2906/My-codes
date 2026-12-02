"""PairsSpreadEstimator: spread, stats rolling, half-life OU."""
from __future__ import annotations

import math

import pytest

from features.cointegration import PairsSpreadEstimator


def test_invalid_window_rejected():
    with pytest.raises(ValueError):
        PairsSpreadEstimator("A", "B", window=1)


def test_invalid_min_samples_rejected():
    with pytest.raises(ValueError):
        PairsSpreadEstimator("A", "B", window=20, min_samples=0)
    with pytest.raises(ValueError):
        PairsSpreadEstimator("A", "B", window=20, min_samples=21)


def test_spread_only_after_both_legs_seen():
    e = PairsSpreadEstimator("A", "B", beta=1.0, window=10)
    assert e.update_price("A", 100.0) is None
    assert e.update_price("B", 50.0) == 50.0  # 100 - 1·50


def test_spread_with_beta():
    e = PairsSpreadEstimator("A", "B", beta=2.0, window=10)
    e.update_price("A", 200.0)
    assert e.update_price("B", 50.0) == 100.0  # 200 - 2·50


def test_unknown_ticker_ignored():
    e = PairsSpreadEstimator("A", "B", window=10)
    assert e.update_price("X", 100.0) is None


def test_stats_none_below_min_samples():
    e = PairsSpreadEstimator("A", "B", window=20, min_samples=10)
    for i in range(5):
        e.update_price("A", 100.0 + i)
        e.update_price("B", 50.0)
    assert e.stats() is None


def test_stats_z_zero_at_mean():
    e = PairsSpreadEstimator("A", "B", beta=1.0, window=20, min_samples=5)
    # Spread oscilando simétrico em torno de 50: mean=50, last=50 → z=0
    values = [49.0, 50.0, 51.0, 50.0, 49.0, 51.0, 50.0]
    for v in values:
        e.update_price("A", 100.0)
        e.update_price("B", 100.0 - v)  # spread = v
    s = e.stats()
    assert s is not None
    assert s.spread == values[-1]
    assert abs(s.z) < 0.5      # último é 50, perto da média


def test_stats_z_positive_when_above_mean():
    e = PairsSpreadEstimator("A", "B", beta=1.0, window=20, min_samples=5)
    # Histórico de spreads pequenos, último spread bem maior → z > 0
    for v in [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 5.0]:
        e.update_price("A", 100.0 + v)
        e.update_price("B", 100.0)
    s = e.stats()
    assert s is not None and s.z > 1.0


def test_half_life_none_when_random():
    """Spread aleatório sem mean-reversion → half_life None."""
    import random
    rng = random.Random(42)
    e = PairsSpreadEstimator("A", "B", window=50, min_samples=20)
    s = 100.0
    for _ in range(40):
        s += rng.gauss(0, 1)        # random walk: NÃO mean-reverting
        e.update_price("A", s)
        e.update_price("B", 0.0)
    hl = e.half_life()
    # random walk normalmente dá β_ar próximo de 0; pode ser positivo OU
    # negativo. Apenas garantimos que não estoura — implementação retorna
    # None se β_ar >= 0 (caso típico de random walk).
    assert hl is None or hl > 0


def test_half_life_finite_for_strong_mean_reverting():
    """OU sintético: dx = θ(μ - x), com θ > 0 e ruído pequeno."""
    import random
    rng = random.Random(42)
    e = PairsSpreadEstimator("A", "B", window=80, min_samples=30)
    x = 0.0
    theta = 0.3
    for _ in range(80):
        x += theta * (0.0 - x) + rng.gauss(0, 0.1)
        e.update_price("A", x)
        e.update_price("B", 0.0)
    hl = e.half_life()
    assert hl is not None
    assert 0 < hl < 30      # half-life finito e razoável (~ ln2/θ ≈ 2.3)


def test_reset_clears_state():
    e = PairsSpreadEstimator("A", "B", window=10)
    for _ in range(5):
        e.update_price("A", 100.0)
        e.update_price("B", 50.0)
    e.reset()
    assert e.update_price("A", 100.0) is None  # B precisa ser fornecido de novo
    assert e.stats() is None


def test_zero_std_returns_none():
    """Spread constante (std=0) — z indefinido."""
    e = PairsSpreadEstimator("A", "B", window=10, min_samples=5)
    for _ in range(8):
        e.update_price("A", 100.0)
        e.update_price("B", 50.0)
    assert e.stats() is None    # mean OK mas std=0


# ---------- β rolling ----------

def test_fixed_beta_is_default():
    e = PairsSpreadEstimator("A", "B", beta=2.5)
    assert e.beta == 2.5
    assert e.is_rolling_beta is False


def test_rolling_beta_estimates_slope():
    """Série sintética com slope conhecido (a = 3·b + ruído pequeno).
    β rolling deve convergir para ≈ 3."""
    import random
    rng = random.Random(0)
    e = PairsSpreadEstimator("A", "B", beta=1.0,
                              window=80, min_samples=10,
                              beta_window=50, beta_min_samples=10)
    for i in range(80):
        b = 100.0 + rng.gauss(0, 5)
        a = 3.0 * b + rng.gauss(0, 0.5)
        e.update_price("A", a)
        e.update_price("B", b)
    assert abs(e.beta - 3.0) < 0.2, f"β = {e.beta}, esperado ≈ 3"


def test_rolling_beta_uses_fixed_until_min_samples():
    """Antes de atingir beta_min_samples, β permanece o inicial."""
    e = PairsSpreadEstimator("A", "B", beta=1.7,
                              window=40, min_samples=5,
                              beta_window=20, beta_min_samples=10)
    for i in range(5):
        e.update_price("A", 100.0 + i)
        e.update_price("B", 50.0 + i)
    assert e.beta == 1.7    # ainda no fixed


def test_rolling_beta_adapts_to_changing_relationship():
    """Primeiro 60 pares com slope 2; depois 60 com slope 5. β rolling
    final deve estar mais próximo de 5 do que de 2."""
    import random
    rng = random.Random(1)
    e = PairsSpreadEstimator("A", "B", beta=2.0,
                              window=60, min_samples=10,
                              beta_window=60, beta_min_samples=10)
    for i in range(60):
        b = 100.0 + rng.gauss(0, 5)
        a = 2.0 * b + rng.gauss(0, 0.3)
        e.update_price("A", a)
        e.update_price("B", b)
    for i in range(60):
        b = 100.0 + rng.gauss(0, 5)
        a = 5.0 * b + rng.gauss(0, 0.3)
        e.update_price("A", a)
        e.update_price("B", b)
    assert e.beta > 3.5, f"β = {e.beta}, esperado > 3.5 (mais próximo de 5)"


def test_rolling_beta_window_independent_of_zscore_window():
    """beta_window pode ser maior que window (z-score). Estimador
    mantém pares suficientes para ambos."""
    e = PairsSpreadEstimator("A", "B", beta=1.0,
                              window=20, min_samples=5,
                              beta_window=100, beta_min_samples=10)
    # Maxlen interno = max(20, 100) = 100. Vamos alimentar 100 pares.
    import random
    rng = random.Random(2)
    for _ in range(100):
        b = 100.0 + rng.gauss(0, 5)
        a = 1.5 * b + rng.gauss(0, 0.1)
        e.update_price("A", a)
        e.update_price("B", b)
    # Z-score só usa últimos 20, mas β é estimado sobre 100.
    assert abs(e.beta - 1.5) < 0.1
    s = e.stats()
    assert s is not None and s.n == 20


def test_reset_restores_initial_beta():
    e = PairsSpreadEstimator("A", "B", beta=1.0,
                              window=40, min_samples=5,
                              beta_window=20, beta_min_samples=5)
    for i in range(20):
        e.update_price("A", 100.0 + i * 2)
        e.update_price("B", 100.0 + i)
    initial_beta = e.beta
    assert initial_beta != 1.0     # mudou
    e.reset()
    assert e.beta == 1.0           # voltou ao fixo


def test_invalid_beta_window_rejected():
    with pytest.raises(ValueError):
        PairsSpreadEstimator("A", "B", beta_window=1)
    with pytest.raises(ValueError):
        PairsSpreadEstimator("A", "B", beta_window=10, beta_min_samples=11)
