"""Estratégia 1 (OBI + VPIN): emite signals corretos a partir de book/tick."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from data.ingestion.bus import MarketDataBus
from data.ingestion.types import Bar, Tick, TickType, TopOfBook
from strategies.base import SignalType
from strategies.ob_imbalance import OrderBookImbalanceStrategy


WDO = "WDOA Curncy"


def _ts(t: int = 0) -> datetime:
    return datetime(2026, 5, 4, 13, 30, tzinfo=timezone.utc) + timedelta(seconds=t)


def _bar(ticker: str = WDO, t: int = 0, close: float = 5_120.0) -> Bar:
    ts = _ts(t)
    return Bar(ticker=ticker, ts_open=ts, ts_close=ts,
               open=close, high=close, low=close, close=close,
               volume=10, num_events=1)


def _book(ticker: str, bid_size: int, ask_size: int, t: int = 0) -> TopOfBook:
    return TopOfBook(ticker=ticker, ts=_ts(t),
                     bid=5_120.0, bid_size=bid_size,
                     ask=5_120.5, ask_size=ask_size)


def _tick(ticker: str, price: float, size: int, t: int = 0) -> Tick:
    return Tick(ticker=ticker, ts=_ts(t), tick_type=TickType.TRADE,
                price=price, size=size)


def _make(**overrides) -> tuple[MarketDataBus, OrderBookImbalanceStrategy]:
    """EMA off (alpha=None) para ter OBI cru nos testes — mais previsível."""
    params = dict(
        ticker=WDO,
        obi_long_threshold=0.20, obi_short_threshold=0.20,
        flat_band=0.05, vpin_max_threshold=0.30,
        vpin_bucket_volume=10, vpin_window_buckets=3, vpin_sigma_window=3,
        obi_ema_alpha=None,
    )
    params.update(overrides)
    bus = MarketDataBus()
    strat = OrderBookImbalanceStrategy(**params)
    strat.bind(bus)
    return bus, strat


def test_no_book_yet_returns_none():
    _, strat = _make()
    sig = strat.on_bar(_bar())
    assert sig is None


def test_obi_long_emits_long():
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30))   # OBI +0.4
    sig = strat.on_bar(_bar())
    assert sig is not None
    assert sig.signal is SignalType.LONG
    assert sig.confidence == pytest.approx(0.4)


def test_obi_short_emits_short():
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=20, ask_size=80))   # OBI -0.6
    sig = strat.on_bar(_bar())
    assert sig is not None
    assert sig.signal is SignalType.SHORT


def test_flat_band_emits_flat_after_long():
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30))   # LONG (+0.4)
    strat.on_bar(_bar(t=0))
    bus.publish_top_of_book(_book(WDO, bid_size=51, ask_size=49))   # ~+0.02 (flat)
    sig = strat.on_bar(_bar(t=60))
    assert sig is not None and sig.signal is SignalType.FLAT


def test_intermediate_zone_keeps_position():
    """OBI +0.10 está entre flat_band (0.05) e long_threshold (0.20)."""
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30))   # LONG (+0.4)
    strat.on_bar(_bar(t=0))
    bus.publish_top_of_book(_book(WDO, bid_size=55, ask_size=45))   # +0.10 (zona)
    sig = strat.on_bar(_bar(t=60))
    assert sig is None, "zona intermediária mantém posição, sem novo signal"


def test_no_repeated_signals_on_same_state():
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30))
    sig1 = strat.on_bar(_bar(t=0))
    sig2 = strat.on_bar(_bar(t=60))
    assert sig1 is not None
    assert sig2 is None, "mesmo estado de sinal não deve re-emitir"


def test_high_vpin_forces_flat_after_long():
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30))    # LONG
    strat.on_bar(_bar(t=0))
    # Alimenta VPIN com fluxo direcional COM variação de magnitude
    # (dp sempre positivo, magnitude varia → σ>0, z>>0, imbalance alto).
    base = 5_120.0
    increments = [1.0, 2.0, 1.5, 2.5, 1.8, 2.2, 1.9, 2.1, 1.7, 2.3, 1.6, 2.4]
    for i, inc in enumerate(increments):
        base += inc
        bus.publish_tick(_tick(WDO, base, size=10, t=i + 1))
    sig = strat.on_bar(_bar(t=60))
    assert sig is not None and sig.signal is SignalType.FLAT
    assert sig.features_triggered.get("reason") == "vpin_toxicity"


def test_session_end_resets_state():
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30))
    strat.on_bar(_bar(t=0))
    strat.on_session_end(_ts().date())
    # Após reset, próximo bar sem book novo retorna None (estado limpo).
    sig = strat.on_bar(_bar(t=60))
    assert sig is None
    # E ao receber novo book LONG, emite LONG (last_signal voltou a FLAT).
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30, t=120))
    sig2 = strat.on_bar(_bar(t=180))
    assert sig2 is not None and sig2.signal is SignalType.LONG


def test_other_ticker_bar_ignored():
    bus, strat = _make()
    bus.publish_top_of_book(_book(WDO, bid_size=70, ask_size=30))
    sig = strat.on_bar(_bar(ticker="OTHER", t=0))
    assert sig is None


def test_invalid_thresholds_rejected():
    with pytest.raises(ValueError):
        OrderBookImbalanceStrategy(ticker=WDO, flat_band=0.0,
                                   obi_long_threshold=0.2, obi_short_threshold=0.2)
    with pytest.raises(ValueError):
        OrderBookImbalanceStrategy(ticker=WDO, flat_band=0.3,
                                   obi_long_threshold=0.2, obi_short_threshold=0.2)
