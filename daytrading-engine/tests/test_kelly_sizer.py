"""KellyFractionalSizer: warmup, win/loss tracking, fração ótima, caps."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backtest.kelly_sizer import KellyFractionalSizer
from strategies.base import Signal, SignalType


def _signal(side: SignalType, conf: float = 1.0) -> Signal:
    return Signal(strategy_id="x",
                  timestamp=datetime(2026, 5, 4, tzinfo=timezone.utc),
                  target_ticker="WDOA Curncy", signal=side, confidence=conf)


def _make(**overrides) -> KellyFractionalSizer:
    params = dict(
        aum_brl=100_000.0, nocional_por_contrato=51_200.0,
        kelly_fraction=0.5, max_fraction=0.25,
        max_contracts=10, min_contracts=1,
        window_trades=30, warmup_trades=10,
    )
    params.update(overrides)
    return KellyFractionalSizer(**params)


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        _make(kelly_fraction=0)
    with pytest.raises(ValueError):
        _make(kelly_fraction=1.5)
    with pytest.raises(ValueError):
        _make(max_fraction=0)
    with pytest.raises(ValueError):
        _make(max_contracts=0)
    with pytest.raises(ValueError):
        _make(window_trades=5, warmup_trades=10)


def test_warmup_returns_min_contracts():
    s = _make(min_contracts=2)
    s.on_trade_pnl(10.0)
    s.on_trade_pnl(-5.0)
    state = s.state()
    assert state.f_star is None
    assert s.target_position(_signal(SignalType.LONG), 0) == 2


def test_flat_signal_returns_zero():
    s = _make()
    for _ in range(15):
        s.on_trade_pnl(1.0)
    assert s.target_position(_signal(SignalType.FLAT), 0) == 0


def test_only_wins_returns_warmup_size():
    """Sem losses no histórico, Kelly indefinido — usa min_contracts."""
    s = _make()
    for _ in range(15):
        s.on_trade_pnl(10.0)
    state = s.state()
    assert state.f_star is None
    assert s.target_position(_signal(SignalType.LONG), 0) == 1


def test_zero_pnl_ignored():
    """Trades com pnl=0 (ex.: flatten EOD a mesmo preço) não contam."""
    s = _make(warmup_trades=5)
    for _ in range(5):
        s.on_trade_pnl(0.0)
    assert s.state().n_trades == 0


def test_kelly_size_grows_with_edge():
    """Edge positivo (mais wins que losses, win > loss) → mais contratos."""
    s = _make(aum_brl=100_000.0, nocional_por_contrato=10_000.0,
              kelly_fraction=1.0, warmup_trades=10, max_fraction=1.0)
    # 10 wins de 100, 5 losses de 50 → p=10/15, b=2 → f* = (0.667*2 - 0.333)/2 = 0.5
    for _ in range(10):
        s.on_trade_pnl(100.0)
    for _ in range(5):
        s.on_trade_pnl(-50.0)
    state = s.state()
    assert state.f_star is not None
    assert state.f_star == pytest.approx(0.5, rel=0.01)
    # f_applied = 0.5 (Kelly cheio) * conf=1 → 50% de 100k = 50k → 5 contratos
    # (4 também aceito por ruído de ponto flutuante no f_star).
    n = s.target_position(_signal(SignalType.LONG, conf=1.0), 0)
    assert n in (4, 5)


def test_kelly_negative_edge_returns_zero():
    """Mais perdas que ganhos → Kelly negativo → não opera."""
    s = _make(warmup_trades=10)
    for _ in range(3):
        s.on_trade_pnl(50.0)
    for _ in range(10):
        s.on_trade_pnl(-100.0)
    state = s.state()
    # f_star negativo seria capado em 0
    assert state.f_star == 0.0
    assert s.target_position(_signal(SignalType.LONG), 0) == 0


def test_max_fraction_cap():
    """Mesmo com Kelly altíssimo, max_fraction limita."""
    s = _make(aum_brl=100_000.0, nocional_por_contrato=10_000.0,
              kelly_fraction=1.0, max_fraction=0.1, warmup_trades=10)
    # Sequência de wins enormes
    for _ in range(15):
        s.on_trade_pnl(1000.0)
    for _ in range(5):
        s.on_trade_pnl(-10.0)
    # f_star pode ser muito alto, mas capamos em 0.1 → 10k de 100k → 1 contrato
    n = s.target_position(_signal(SignalType.LONG), 0)
    assert n <= 1


def test_max_contracts_cap():
    """Mesmo com fração alta e nocional pequeno, max_contracts limita."""
    s = _make(aum_brl=1_000_000.0, nocional_por_contrato=1_000.0,
              kelly_fraction=1.0, max_fraction=1.0, max_contracts=5,
              warmup_trades=10)
    for _ in range(10):
        s.on_trade_pnl(100.0)
    for _ in range(5):
        s.on_trade_pnl(-50.0)
    n = s.target_position(_signal(SignalType.LONG), 0)
    assert n <= 5


def test_confidence_scales_size():
    """Signal com confidence baixa reduz o tamanho."""
    s = _make(aum_brl=100_000.0, nocional_por_contrato=10_000.0,
              kelly_fraction=1.0, max_fraction=1.0, warmup_trades=10)
    for _ in range(10):
        s.on_trade_pnl(100.0)
    for _ in range(5):
        s.on_trade_pnl(-50.0)
    n_full = s.target_position(_signal(SignalType.LONG, conf=1.0), 0)
    n_half = s.target_position(_signal(SignalType.LONG, conf=0.5), 0)
    assert n_half < n_full
    assert n_half >= 1   # respeita min_contracts


def test_short_returns_negative():
    s = _make(warmup_trades=5)
    for _ in range(5):
        s.on_trade_pnl(10.0)
    n = s.target_position(_signal(SignalType.SHORT), 0)
    assert n < 0


def test_window_rolls():
    """Após N+1 trades, o mais antigo é descartado."""
    s = _make(window_trades=5, warmup_trades=3)
    # 5 trades, todos vencedores
    for _ in range(5):
        s.on_trade_pnl(50.0)
    # Adiciona mais 5 perdedores → janela = só perdedores
    for _ in range(5):
        s.on_trade_pnl(-30.0)
    state = s.state()
    # Janela tem só os 5 últimos (todos negativos). Sem wins → state
    # retorna None (Kelly indefinido, sem ambos os lados).
    assert state.win_prob is None
    # E target_position cai em min_contracts.
    assert s.target_position(_signal(SignalType.LONG), 0) == 1


def test_update_aum_changes_size():
    s = _make(aum_brl=100_000.0, nocional_por_contrato=10_000.0,
              kelly_fraction=1.0, max_fraction=1.0, warmup_trades=10)
    for _ in range(10):
        s.on_trade_pnl(100.0)
    for _ in range(5):
        s.on_trade_pnl(-50.0)
    n_before = s.target_position(_signal(SignalType.LONG), 0)
    s.update_aum(200_000.0)
    n_after = s.target_position(_signal(SignalType.LONG), 0)
    assert n_after >= n_before * 1.5    # AUM dobrou → contratos quase dobram
