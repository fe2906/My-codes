"""RegimeFilter: gate de entradas baseado no estado atual do HMM."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, TopOfBook
from features.regime.filter import RegimeFilter
from features.regime.hmm import HMMRegimeDetector
from strategies.base import SignalType, normalize_signals
from strategies.ob_imbalance import OrderBookImbalanceStrategy


T = "WDOA Curncy"


def _ts(t: int = 0) -> datetime:
    return datetime(2026, 5, 4, 13, 0, tzinfo=timezone.utc) + timedelta(seconds=t)


# ---------- RegimeFilter unit ----------

def test_invalid_mode_rejected():
    det = MagicMock(spec=HMMRegimeDetector)
    with pytest.raises(ValueError):
        RegimeFilter(detector=det, mode="bogus")


def test_no_state_blocks():
    """Durante warmup → can_trade False."""
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = None
    f = RegimeFilter(detector=det)
    assert f.can_trade(T) is False


def test_low_vol_only_state_matches_target():
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 0
    det.low_vol_state.return_value = 0
    f = RegimeFilter(detector=det, mode="low_vol_only")
    assert f.can_trade(T) is True


def test_low_vol_only_state_does_not_match_target():
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 1
    det.low_vol_state.return_value = 0
    f = RegimeFilter(detector=det, mode="low_vol_only")
    assert f.can_trade(T) is False


def test_low_vol_state_unavailable_blocks():
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 0
    det.low_vol_state.return_value = None
    f = RegimeFilter(detector=det, mode="low_vol_only")
    assert f.can_trade(T) is False


def test_any_mode_passes_when_state_known():
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 1
    f = RegimeFilter(detector=det, mode="any")
    assert f.can_trade(T) is True


def test_any_mode_blocks_during_warmup():
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = None
    f = RegimeFilter(detector=det, mode="any")
    assert f.can_trade(T) is False


# ---------- Integração com OrderBookImbalanceStrategy ----------

def _book(bid_size: int, ask_size: int, t: int = 0) -> TopOfBook:
    return TopOfBook(ticker=T, ts=_ts(t),
                     bid=5_120.0, bid_size=bid_size,
                     ask=5_120.5, ask_size=ask_size)


def _bar(close: float = 5_120.0, t: int = 0) -> Bar:
    ts = _ts(t)
    return Bar(ticker=T, ts_open=ts, ts_close=ts,
               open=close, high=close, low=close, close=close,
               volume=10, num_events=1)


def test_strategy_with_filter_allows_when_regime_ok():
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 0
    det.low_vol_state.return_value = 0
    bus = MarketDataBus()
    strat = OrderBookImbalanceStrategy(
        ticker=T, obi_long_threshold=0.20, obi_short_threshold=0.20,
        flat_band=0.05, vpin_max_threshold=0.30,
        vpin_bucket_volume=10, vpin_window_buckets=3, vpin_sigma_window=4,
        obi_ema_alpha=None,
        regime_filter=RegimeFilter(detector=det),
    )
    strat.bind(bus)
    bus.publish_top_of_book(_book(70, 30))
    sig = strat.on_bar(_bar())
    assert sig is not None and sig.signal is SignalType.LONG


def test_strategy_with_filter_blocks_when_regime_bad():
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 1   # NÃO é low_vol_state
    det.low_vol_state.return_value = 0
    bus = MarketDataBus()
    strat = OrderBookImbalanceStrategy(
        ticker=T, obi_long_threshold=0.20, obi_short_threshold=0.20,
        flat_band=0.05, vpin_max_threshold=0.30,
        vpin_bucket_volume=10, vpin_window_buckets=3, vpin_sigma_window=4,
        obi_ema_alpha=None,
        regime_filter=RegimeFilter(detector=det),
    )
    strat.bind(bus)
    bus.publish_top_of_book(_book(70, 30))
    sig = strat.on_bar(_bar())
    assert sig is None


def test_strategy_filter_does_not_block_flat():
    """Saída (FLAT) deve passar mesmo com regime ruim — fechar é seguro."""
    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 1  # ruim
    det.low_vol_state.return_value = 0
    bus = MarketDataBus()
    strat = OrderBookImbalanceStrategy(
        ticker=T, obi_long_threshold=0.20, obi_short_threshold=0.20,
        flat_band=0.05, vpin_max_threshold=0.30,
        vpin_bucket_volume=10, vpin_window_buckets=3, vpin_sigma_window=4,
        obi_ema_alpha=None,
        regime_filter=RegimeFilter(detector=det),
    )
    strat.bind(bus)
    # Forçar last_signal = LONG (sem passar pelo filter — manualmente).
    strat._last_signal = SignalType.LONG  # noqa: SLF001
    bus.publish_top_of_book(_book(50, 50))    # OBI=0, dentro de flat_band
    sig = strat.on_bar(_bar())
    # FLAT deveria ser emitido (transição LONG→FLAT) mesmo com regime bad.
    assert sig is not None and sig.signal is SignalType.FLAT


# ---------- Integração com MeanReversionPairsStrategy ----------

def test_pairs_strategy_with_filter():
    """Pair strategy bloqueia entradas quando filter rejeita ambos os tickers."""
    import random
    from strategies.mean_reversion import MeanReversionPairsStrategy

    det = MagicMock(spec=HMMRegimeDetector)
    det.current_state.return_value = 1
    det.low_vol_state.return_value = 0

    WIN, WDO = "XBA Index", "WDOA Curncy"
    bus = MarketDataBus()
    s = MeanReversionPairsStrategy(
        ticker_a=WIN, ticker_b=WDO, beta=25.0,
        lookback_bars=80, min_samples=15,
        entry_sigma=2.0, exit_sigma=0.5,
        max_half_life_bars=50.0,
        regime_filter=RegimeFilter(detector=det),
    )
    s.bind(bus)

    rng = random.Random(0)
    spread = 0.0
    for i in range(80):
        spread += 0.3 * (0.0 - spread) + rng.gauss(0, 2.0)
        s.on_bar(Bar(WIN, _ts(i*60), _ts(i*60), 130_000.0 + spread,
                     130_000.0 + spread, 130_000.0 + spread, 130_000.0 + spread,
                     10, 1))
        s.on_bar(Bar(WDO, _ts(i*60+1), _ts(i*60+1), 5_200.0,
                     5_200.0, 5_200.0, 5_200.0, 10, 1))
    # Spike — sem filter, emitiria SHORT/LONG. Com filter rejeitando: bloqueado.
    out = normalize_signals(s.on_bar(Bar(WIN, _ts(50_000), _ts(50_000),
                                          130_010.0, 130_010.0,
                                          130_010.0, 130_010.0, 10, 1)))
    out += normalize_signals(s.on_bar(Bar(WDO, _ts(50_001), _ts(50_001),
                                           5_200.0, 5_200.0,
                                           5_200.0, 5_200.0, 10, 1)))
    # Filter blocking entries: out vazio.
    assert out == []
