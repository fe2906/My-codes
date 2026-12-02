"""MeanReversionPairsStrategy: emite signals para par WIN/WDO baseado em z-score."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar
from strategies.base import SignalType, normalize_signals
from strategies.mean_reversion import MeanReversionPairsStrategy


WIN = "XBA Index"
WDO = "WDOA Curncy"


def _ts(t: int = 0) -> datetime:
    return datetime(2026, 5, 4, 13, 0, tzinfo=timezone.utc) + timedelta(seconds=t)


def _bar(ticker: str, close: float, t: int = 0) -> Bar:
    ts = _ts(t)
    return Bar(ticker=ticker, ts_open=ts, ts_close=ts,
               open=close, high=close, low=close, close=close,
               volume=10, num_events=1)


def _make(**overrides) -> MeanReversionPairsStrategy:
    params = dict(
        ticker_a=WIN, ticker_b=WDO, beta=25.0,
        lookback_bars=40, min_samples=20,
        entry_sigma=2.0, exit_sigma=0.5,
        max_half_life_bars=50.0,
    )
    params.update(overrides)
    bus = MarketDataBus()
    s = MeanReversionPairsStrategy(**params)
    s.bind(bus)
    return s


def _feed_pair(strat, win_prices, wdo_prices, base_t=0):
    """Alimenta a estratégia com pares de bars; devolve a última lista de sinais."""
    last_signals = []
    for i, (wp, dp) in enumerate(zip(win_prices, wdo_prices)):
        t = base_t + i * 60
        normalize_signals(strat.on_bar(_bar(WIN, wp, t)))
        last_signals = normalize_signals(strat.on_bar(_bar(WDO, dp, t + 1)))
    return last_signals


def test_invalid_sigmas_rejected():
    with pytest.raises(ValueError):
        MeanReversionPairsStrategy(
            ticker_a=WIN, ticker_b=WDO,
            entry_sigma=1.0, exit_sigma=2.0,  # exit > entry
        )


def test_other_ticker_ignored():
    s = _make()
    sig = s.on_bar(_bar("OTHER", 100.0))
    assert sig == [] or sig is None


def test_no_signal_below_min_samples():
    s = _make(min_samples=20)
    out = _feed_pair(
        s,
        win_prices=[130_000.0 + i for i in range(5)],
        wdo_prices=[5_120.0 for _ in range(5)],
    )
    assert out == []


def _ou_warmup(s, n=80, theta=0.3, sigma=2.0, base_t=0, seed=0):
    """Alimenta o estimator com spread mean-revertendo (OU sintético) para
    que half_life fique finito antes do teste de cruzamento."""
    import random
    rng = random.Random(seed)
    spread = 0.0
    for i in range(n):
        spread += theta * (0.0 - spread) + rng.gauss(0, sigma)
        # Como β=25 e WDO fixo a 5200: spread = WIN - 130000 → WIN = 130000 + spread
        s.on_bar(_bar(WIN, 130_000.0 + spread, base_t + i * 60))
        s.on_bar(_bar(WDO, 5_200.0, base_t + i * 60 + 1))


def _spread_to_win(spread: float) -> float:
    return 130_000.0 + spread


def test_high_z_emits_short_a_long_b():
    """spread alto (>= +entry_sigma) → SHORT WIN, LONG WDO.
    Usamos warmup OU longo + spike moderado para que o filtro de half_life
    continue válido (outlier não domina a regressão AR)."""
    s = _make(min_samples=15, lookback_bars=80,
              entry_sigma=2.0, max_half_life_bars=50.0)
    _ou_warmup(s, n=80)
    # +10 pontos é bem acima de std~3 (z~3) mas pequeno o suficiente para
    # não destruir a regressão AR.
    o1 = normalize_signals(s.on_bar(_bar(WIN, _spread_to_win(10.0), 50_000)))
    o2 = normalize_signals(s.on_bar(_bar(WDO, 5_200.0, 50_001)))
    sides = {sig.target_ticker: sig.signal for sig in o1 + o2}
    assert sides.get(WIN) is SignalType.SHORT, f"signals={o1+o2}"
    assert sides.get(WDO) is SignalType.LONG


def test_low_z_emits_long_a_short_b():
    """spread baixo (<= -entry_sigma) → LONG WIN, SHORT WDO."""
    s = _make(min_samples=15, lookback_bars=80,
              entry_sigma=2.0, max_half_life_bars=50.0)
    _ou_warmup(s, n=80)
    o1 = normalize_signals(s.on_bar(_bar(WIN, _spread_to_win(-10.0), 50_000)))
    o2 = normalize_signals(s.on_bar(_bar(WDO, 5_200.0, 50_001)))
    sides = {sig.target_ticker: sig.signal for sig in o1 + o2}
    assert sides.get(WIN) is SignalType.LONG, f"signals={o1+o2}"
    assert sides.get(WDO) is SignalType.SHORT


def test_high_half_life_blocks_entry():
    """Random-walk historic → half_life None → estratégia força FLAT, não entra."""
    import random
    rng = random.Random(7)
    s = _make(min_samples=20, entry_sigma=2.0, max_half_life_bars=20.0)
    # Random walk dos preços do A; B fixo. Spread random walk → half_life None.
    win_p = 130_000.0
    win_hist = []
    for _ in range(30):
        win_p += rng.gauss(0, 5)
        win_hist.append(win_p)
    wdo_hist = [5_200.0 for _ in range(30)]
    out = _feed_pair(s, win_hist, wdo_hist)
    # Pode emitir FLAT (filtro de qualidade), mas nunca LONG/SHORT.
    for sig in out:
        assert sig.signal in (SignalType.FLAT,), \
            f"esperado nenhuma entry com half-life inválido, veio {sig.signal}"


def test_session_end_resets_state():
    s = _make(min_samples=15, entry_sigma=2.0, max_half_life_bars=1e9)
    win_hist = [130_000.0 + (i % 2) for i in range(20)]
    wdo_hist = [5_200.0 for _ in range(20)]
    _feed_pair(s, win_hist, wdo_hist)
    s.on_session_end(None)
    # Após reset, primeiro bar não emite signal — janela está vazia.
    out = normalize_signals(s.on_bar(_bar(WIN, 130_500.0)))
    assert out == []


def test_no_repeated_signal_in_stable_state():
    s = _make(min_samples=15, lookback_bars=80,
              entry_sigma=2.0, max_half_life_bars=50.0)
    _ou_warmup(s, n=80)
    out_1 = normalize_signals(s.on_bar(_bar(WIN, _spread_to_win(10.0), 50_000))) + \
            normalize_signals(s.on_bar(_bar(WDO, 5_200.0, 50_001)))
    assert len(out_1) >= 1
    out_2 = normalize_signals(s.on_bar(_bar(WIN, _spread_to_win(10.0), 50_010))) + \
            normalize_signals(s.on_bar(_bar(WDO, 5_200.0, 50_011)))
    assert out_2 == []


def test_loader_builds_strategy():
    """Smoke test: o loader instancia a estratégia a partir do yaml default."""
    from strategies.loader import load_strategies
    loaded = load_strategies()
    by_id = {s.id: s for s in loaded}
    assert "mean_reversion_win_wdo_v1" in by_id
    s = by_id["mean_reversion_win_wdo_v1"]
    assert isinstance(s, MeanReversionPairsStrategy)
    assert s.target_tickers == (WIN, WDO)
