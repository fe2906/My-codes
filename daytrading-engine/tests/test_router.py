"""Garante que o router em PAPER nunca toca em código LIVE."""
from __future__ import annotations

import sys

from config.environment import ExecutionEnvironment
from execution import OrderRouter
from execution.base import Order, OrderSide, OrderType
from execution.paper import PaperExecutor


def test_paper_router_does_not_import_emsx():
    # Limpa caches anteriores para que a asserção reflita o estado deste teste.
    sys.modules.pop("execution.emsx", None)
    router = OrderRouter(ExecutionEnvironment.PAPER)
    assert isinstance(router.executor, PaperExecutor)
    assert "execution.emsx" not in sys.modules


def test_paper_router_executes_round_trip():
    router = OrderRouter(ExecutionEnvironment.PAPER)
    order = Order(
        ticker="WDOA Curncy",
        side=OrderSide.BUY,
        quantity=2,
        order_type=OrderType.MARKET,
        reference_price=5_120.5,
        strategy_id="ob_imbalance_v1",
    )
    fill = router.submit(order)
    assert fill.price == 5_120.5
    assert fill.quantity == 2
    assert router.position("WDOA Curncy") == 2
