"""Verifica a lógica do `RealBloombergFeed` que NÃO precisa de terminal:

- subscribe é idempotente (não envia tickers já ativos)
- _resubscribe_all re-envia TODOS os tickers ativos após reconexão
- métricas (is_connection_down, reconnect_count) refletem o estado

Conexão real ao Bloomberg fica em testes de integração (não rodam em CI).
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

pytest.importorskip("blpapi")

from data.ingestion.bloomberg_feed import RealBloombergFeed  # noqa: E402
from data.ingestion.bus import MarketDataBus  # noqa: E402


def _feed_with_fake_session() -> RealBloombergFeed:
    feed = RealBloombergFeed(MarketDataBus())
    feed._session = MagicMock(name="session")
    return feed


def test_subscribe_is_idempotent_at_session_level():
    feed = _feed_with_fake_session()
    feed.subscribe(["WDOA Curncy", "XBA Index"])
    assert feed._session.subscribe.call_count == 1
    assert feed.active_tickers() == {"WDOA Curncy", "XBA Index"}

    feed.subscribe(["WDOA Curncy"])  # já ativo → no-op
    assert feed._session.subscribe.call_count == 1

    feed.subscribe(["XBA Index", "PETR4 BS Equity"])  # só o novo é enviado
    assert feed._session.subscribe.call_count == 2
    assert feed.active_tickers() == {"WDOA Curncy", "XBA Index", "PETR4 BS Equity"}


def test_resubscribe_all_sends_every_active_ticker():
    feed = _feed_with_fake_session()
    feed.subscribe(["WDOA Curncy", "XBA Index"])
    feed._session.reset_mock()

    feed._resubscribe_all()
    assert feed._session.subscribe.call_count == 1
    assert feed.reconnect_count == 1
    assert feed.active_tickers() == {"WDOA Curncy", "XBA Index"}


def test_resubscribe_all_noop_when_nothing_active():
    feed = _feed_with_fake_session()
    feed._resubscribe_all()
    assert feed._session.subscribe.call_count == 0
    assert feed.reconnect_count == 0


def test_session_status_handler_triggers_resubscribe_after_down_then_up():
    feed = _feed_with_fake_session()
    feed.subscribe(["WDOA Curncy"])
    feed._session.reset_mock()

    down = MagicMock()
    down.messageType.return_value = "SessionConnectionDown"
    feed._handle_session_status(down)
    assert feed.is_connection_down is True

    up = MagicMock()
    up.messageType.return_value = "SessionConnectionUp"
    feed._handle_session_status(up)
    assert feed.is_connection_down is False
    assert feed.reconnect_count == 1
    assert feed._session.subscribe.call_count == 1


def test_session_up_without_prior_down_does_nothing():
    feed = _feed_with_fake_session()
    feed.subscribe(["WDOA Curncy"])
    feed._session.reset_mock()

    up = MagicMock()
    up.messageType.return_value = "SessionConnectionUp"
    feed._handle_session_status(up)
    assert feed.reconnect_count == 0
    assert feed._session.subscribe.call_count == 0
