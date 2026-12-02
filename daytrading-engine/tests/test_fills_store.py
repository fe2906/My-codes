"""FillsStore: persistência SQLite + integração com PaperExecutor via callback."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from account.fills_store import FillsStore
from execution.base import Fill, Order, OrderSide, OrderType
from execution.paper import PaperExecutor


def _ts(s: str = "2026-05-04T13:30:00") -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _fill(order_id: str, ticker: str, side: OrderSide, qty: int, price: float,
          ts: datetime, sid: str | None = None, fees: float = 0.0) -> Fill:
    return Fill(order_id=order_id, ticker=ticker, side=side, quantity=qty,
                price=price, timestamp=ts, fees=fees, strategy_id=sid)


@pytest.fixture
def store(tmp_path):
    return FillsStore(db_path=tmp_path / "fills.db")


def test_empty_store_count_zero(store):
    assert store.count() == 0


def test_record_and_count(store):
    store.record(_fill("PAPER-1", "WDOA Curncy", OrderSide.BUY, 1, 5_120.0, _ts()))
    assert store.count() == 1


def test_query_round_trips_fields(store):
    f = _fill("PAPER-1", "WDOA Curncy", OrderSide.BUY, 2, 5_120.5, _ts(),
              sid="ob_imbalance_v1__WDOA", fees=0.24)
    store.record(f)
    out = store.query()
    assert len(out) == 1
    g = out[0]
    assert g.order_id == "PAPER-1"
    assert g.ticker == "WDOA Curncy"
    assert g.side is OrderSide.BUY
    assert g.quantity == 2
    assert g.price == 5_120.5
    assert g.fees == 0.24
    assert g.strategy_id == "ob_imbalance_v1__WDOA"


def test_query_filter_by_ticker(store):
    store.record(_fill("PAPER-1", "WDOA Curncy", OrderSide.BUY, 1, 5_120.0, _ts()))
    store.record(_fill("PAPER-2", "XBA Index", OrderSide.SELL, 1, 130_000.0, _ts()))
    out = store.query(ticker="WDOA Curncy")
    assert len(out) == 1 and out[0].ticker == "WDOA Curncy"


def test_query_filter_by_strategy(store):
    store.record(_fill("PAPER-1", "WDOA Curncy", OrderSide.BUY, 1, 5_120.0, _ts(),
                       sid="ob_imbalance_v1__WDOA"))
    store.record(_fill("PAPER-2", "WDOA Curncy", OrderSide.SELL, 1, 5_125.0, _ts(),
                       sid="__flatten_eod__"))
    out = store.query(strategy_id="__flatten_eod__")
    assert len(out) == 1 and out[0].order_id == "PAPER-2"


def test_query_filter_by_time_range(store):
    t0 = _ts("2026-05-04T13:30:00")
    t1 = _ts("2026-05-04T13:31:00")
    t2 = _ts("2026-05-04T13:32:00")
    store.record(_fill("a", "X", OrderSide.BUY, 1, 100, t0))
    store.record(_fill("b", "X", OrderSide.BUY, 1, 100, t1))
    store.record(_fill("c", "X", OrderSide.BUY, 1, 100, t2))
    out = store.query(since=t1, until=t2)
    assert [f.order_id for f in out] == ["b"]


def test_query_orders_by_timestamp(store):
    later = _ts() + timedelta(seconds=60)
    store.record(_fill("PAPER-2", "X", OrderSide.BUY, 1, 100, later))
    store.record(_fill("PAPER-1", "X", OrderSide.BUY, 1, 100, _ts()))
    out = store.query()
    assert [f.order_id for f in out] == ["PAPER-1", "PAPER-2"]


def test_query_limit(store):
    for i in range(5):
        store.record(_fill(f"P-{i}", "X", OrderSide.BUY, 1, 100,
                          _ts() + timedelta(seconds=i)))
    out = store.query(limit=2)
    assert len(out) == 2


def test_persistence_across_instances(tmp_path):
    p = tmp_path / "fills.db"
    s1 = FillsStore(db_path=p)
    s1.record(_fill("PAPER-1", "X", OrderSide.BUY, 1, 100, _ts()))
    s2 = FillsStore(db_path=p)
    assert s2.count() == 1


# ---------- integração com PaperExecutor ----------

def test_executor_callback_persists_fill(tmp_path):
    store = FillsStore(db_path=tmp_path / "fills.db")
    executor = PaperExecutor(on_fill=store.record)
    order = Order(ticker="WDOA Curncy", side=OrderSide.BUY, quantity=1,
                  order_type=OrderType.MARKET, reference_price=5_120.0,
                  strategy_id="ob_imbalance_v1__WDOA")
    executor.submit_order(order)
    assert store.count() == 1
    out = store.query()
    assert out[0].ticker == "WDOA Curncy"
    assert out[0].strategy_id == "ob_imbalance_v1__WDOA"


def test_executor_callback_failure_does_not_break_fill(tmp_path, capsys):
    """Erro no callback de persistência não pode quebrar o fill em si."""
    def bad_observer(fill):
        raise RuntimeError("simulated DB failure")
    executor = PaperExecutor(on_fill=bad_observer)
    order = Order(ticker="WDOA Curncy", side=OrderSide.BUY, quantity=1,
                  order_type=OrderType.MARKET, reference_price=5_120.0)
    fill = executor.submit_order(order)  # não deve raise
    assert fill.ticker == "WDOA Curncy"
    assert executor.get_position("WDOA Curncy") == 1
    captured = capsys.readouterr()
    assert "raised" in captured.out


def test_set_on_fill_after_construction(tmp_path):
    """Permite wire-up pós-construção (cenário do runner com OrderRouter)."""
    store = FillsStore(db_path=tmp_path / "fills.db")
    executor = PaperExecutor()
    executor.set_on_fill(store.record)
    order = Order(ticker="WDOA Curncy", side=OrderSide.BUY, quantity=1,
                  order_type=OrderType.MARKET, reference_price=5_120.0)
    executor.submit_order(order)
    assert store.count() == 1
