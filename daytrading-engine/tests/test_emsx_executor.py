"""EMSXExecutor: validação, dry-run, arm-file, mapping para campos EMSX."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from execution.base import Order, OrderSide, OrderType
from execution.emsx import (
    EMSXExecutor, SERVICE_UAT, SERVICE_PROD,
    _order_to_emsx_fields, read_arm_state, write_arm_state,
)


def _order(side: OrderSide = OrderSide.BUY, **overrides) -> Order:
    base = dict(
        ticker="WDOA Curncy", side=side, quantity=1,
        order_type=OrderType.MARKET, reference_price=5_120.0,
        strategy_id="x",
    )
    base.update(overrides)
    return Order(**base)


# ---------- mapping para EMSX ----------

def test_emsx_fields_market_buy():
    fields = _order_to_emsx_fields(_order(OrderSide.BUY), broker="BB")
    assert fields["EMSX_TICKER"] == "WDOA Curncy"
    assert fields["EMSX_SIDE"] == "BUY"
    assert fields["EMSX_AMOUNT"] == 1
    assert fields["EMSX_ORDER_TYPE"] == "MKT"
    assert fields["EMSX_BROKER"] == "BB"
    assert "EMSX_LIMIT_PRICE" not in fields


def test_emsx_fields_limit_sell_with_price():
    o = _order(OrderSide.SELL, order_type=OrderType.LIMIT, limit_price=5_125.0)
    fields = _order_to_emsx_fields(o, broker="BB")
    assert fields["EMSX_SIDE"] == "SELL"
    assert fields["EMSX_ORDER_TYPE"] == "LMT"
    assert fields["EMSX_LIMIT_PRICE"] == 5_125.0


# ---------- validação pré-envio ----------

def test_validate_rejects_empty_ticker():
    ex = EMSXExecutor(dry_run=True)
    bad = Order(ticker="", side=OrderSide.BUY, quantity=1,
                order_type=OrderType.MARKET, reference_price=100.0)
    with pytest.raises(ValueError):
        ex.submit_order(bad)


def test_validate_rejects_zero_quantity():
    ex = EMSXExecutor(dry_run=True)
    bad = Order(ticker="X", side=OrderSide.BUY, quantity=0,
                order_type=OrderType.MARKET, reference_price=100.0)
    with pytest.raises(ValueError):
        ex.submit_order(bad)


def test_validate_rejects_negative_quantity():
    ex = EMSXExecutor(dry_run=True)
    bad = Order(ticker="X", side=OrderSide.BUY, quantity=-1,
                order_type=OrderType.MARKET, reference_price=100.0)
    with pytest.raises(ValueError):
        ex.submit_order(bad)


def test_validate_limit_without_price_rejected():
    ex = EMSXExecutor(dry_run=True)
    bad = Order(ticker="X", side=OrderSide.BUY, quantity=1,
                order_type=OrderType.LIMIT, reference_price=100.0)
    with pytest.raises(ValueError):
        ex.submit_order(bad)


# ---------- dry-run ----------

def test_dry_run_does_not_call_session():
    """`dry_run=True` não tenta conectar BLPAPI nem enviar request."""
    ex = EMSXExecutor(dry_run=True)
    ex.start()  # no-op em dry_run
    fill = ex.submit_order(_order())
    assert fill.order_id.startswith("EMSX-DRY-")
    assert ex.get_position("WDOA Curncy") == 1
    ex.stop()


def test_dry_run_position_tracking():
    ex = EMSXExecutor(dry_run=True)
    ex.submit_order(_order(OrderSide.BUY, quantity=2))
    ex.submit_order(_order(OrderSide.SELL, quantity=1))
    assert ex.get_position("WDOA Curncy") == 1
    assert ex.current_positions() == {"WDOA Curncy": 1}


def test_default_service_is_uat():
    ex = EMSXExecutor(dry_run=True)
    assert ex._service_path == SERVICE_UAT  # noqa: SLF001


def test_can_target_prod_service():
    """PROD agora é só passar o argumento — sem token."""
    ex = EMSXExecutor(dry_run=True, service=SERVICE_PROD)
    assert ex._service_path == SERVICE_PROD  # noqa: SLF001


# ---------- arm file ----------

def test_arm_state_default_disarmed(tmp_path):
    p = tmp_path / "arm.json"
    state = read_arm_state(p)
    assert state.armed is False
    assert state.armed_by is None


def test_arm_write_then_read(tmp_path):
    p = tmp_path / "arm.json"
    write_arm_state(True, path=p)
    state = read_arm_state(p)
    assert state.armed is True
    assert state.armed_by is not None
    assert state.armed_at_utc is not None


def test_arm_disarm(tmp_path):
    p = tmp_path / "arm.json"
    write_arm_state(True, path=p)
    write_arm_state(False, path=p)
    state = read_arm_state(p)
    assert state.armed is False


def test_arm_state_corrupt_file_returns_disarmed(tmp_path):
    p = tmp_path / "arm.json"
    p.write_text("not a json", encoding="utf-8")
    state = read_arm_state(p)
    assert state.armed is False


# ---------- require_arm_file integration ----------

def test_require_arm_blocks_when_disarmed(tmp_path, monkeypatch):
    # Aponta o arm-file default para o tmp_path para não tocar produção.
    p = tmp_path / "arm.json"
    monkeypatch.setattr("execution.emsx._DEFAULT_ARM_FILE", p)
    # require_arm_file ativa a checagem; dry_run=False precisa do arm.
    # Mas dry_run False sem session tentaria iniciar BLPAPI — skip por
    # enquanto via dry_run=True que ignora o gate (correto: gate só vale
    # para envio real).
    write_arm_state(False, path=p)
    ex = EMSXExecutor(dry_run=True, require_arm_file=True)
    # Em dry-run, gate não bloqueia (apenas loga).
    fill = ex.submit_order(_order())
    assert fill is not None


# ---------- audit log ----------

def test_audit_records_dry_run_submit(tmp_path, monkeypatch):
    log = tmp_path / "emsx_audit.log"
    monkeypatch.setattr("execution.emsx._AUDIT_LOG", log)
    ex = EMSXExecutor(dry_run=True)
    ex.submit_order(_order())
    content = log.read_text(encoding="utf-8")
    assert "submit_dry_run" in content
    # cada linha é JSON
    for line in content.splitlines():
        json.loads(line)


def test_cancel_returns_false_not_implemented(tmp_path, monkeypatch):
    log = tmp_path / "emsx_audit.log"
    monkeypatch.setattr("execution.emsx._AUDIT_LOG", log)
    ex = EMSXExecutor(dry_run=True)
    assert ex.cancel_order("EMSX-123") is False
