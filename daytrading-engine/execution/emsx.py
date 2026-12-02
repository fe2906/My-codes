"""EMSXExecutor — execução real via BLPAPI EMSX.

Gates de produto:
1. Este módulo só é importado pelo `OrderRouter` quando `env=LIVE`. O
   `config/environment.get_environment()` exige `TRADING_ENV=LIVE` + frase
   curta `ATIVAR LIVE` no startup (única cerimônia de ativação).
2. `submit_order` valida os campos da Order. Falha de validação levanta
   exceção e não envia request.
3. Toda submissão e resposta vão para `logs/emsx_audit.log`.

Defaults conservadores:
- `service="//blp/emsx.uat"` (sandbox). Para PROD, passe
  `service="//blp/emsx.prod"` no construtor.
- `dry_run=True` por padrão — monta o request e loga, mas não envia.
  Para enviar de fato, `EMSXExecutor(..., dry_run=False)`.

Status de fills:
A versão atual envia `CreateOrderAndRouteEx` síncrono e usa o
`EMSX_SEQUENCE` retornado como `order_id`. **Não** assina o serviço de
status para reconciliar fills assíncronos — em produção real, isso é
desejável; até lá, recomenda-se reconciliar com o blotter EMSX no fim do
dia. Marcado como `_TODO_FILL_TRACKING` no método `_send_real`.
"""
from __future__ import annotations

import getpass
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any

from execution.base import BaseExecutor, Fill, Order, OrderSide, OrderType

SERVICE_UAT = "//blp/emsx.uat"
SERVICE_PROD = "//blp/emsx.prod"
SERVICE_BETA = "//blp/emsx.beta"

DEFAULT_BROKER = "BB"
DEFAULT_HAND_INST = "ANY"
DEFAULT_TIF = "DAY"

_AUDIT_LOG = Path(__file__).resolve().parents[1] / "logs" / "emsx_audit.log"
_DEFAULT_ARM_FILE = (
    Path(__file__).resolve().parents[1] / "data" / "cache" / "live_arm_state.json"
)


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def _audit(event: str, **fields: Any) -> None:
    _AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "user": _user(),
        "event": event,
        **fields,
    }
    with _AUDIT_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


@dataclass(frozen=True)
class ArmState:
    """Estado simples de "armado para LIVE". Persistido em arquivo pelo
    dashboard; consultado opcionalmente pelo executor."""
    armed: bool
    armed_by: str | None
    armed_at_utc: datetime | None


def read_arm_state(path: Path | None = None) -> ArmState:
    p = Path(path) if path else _DEFAULT_ARM_FILE
    if not p.exists():
        return ArmState(armed=False, armed_by=None, armed_at_utc=None)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return ArmState(armed=False, armed_by=None, armed_at_utc=None)
    return ArmState(
        armed=bool(data.get("armed", False)),
        armed_by=data.get("armed_by"),
        armed_at_utc=(
            datetime.fromisoformat(data["armed_at_utc"])
            if data.get("armed_at_utc") else None
        ),
    )


def write_arm_state(armed: bool, *, path: Path | None = None) -> ArmState:
    p = Path(path) if path else _DEFAULT_ARM_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    state = ArmState(armed=armed, armed_by=_user(), armed_at_utc=now)
    p.write_text(json.dumps({
        "armed": state.armed,
        "armed_by": state.armed_by,
        "armed_at_utc": state.armed_at_utc.isoformat() if state.armed_at_utc else None,
    }, indent=2), encoding="utf-8")
    _audit("arm_armed" if armed else "arm_disarmed")
    return state


class EMSXExecutor(BaseExecutor):
    def __init__(
        self,
        *,
        service: str = SERVICE_UAT,
        host: str = "localhost",
        port: int = 8194,
        broker: str = DEFAULT_BROKER,
        dry_run: bool = True,
        require_arm_file: bool = False,
    ) -> None:
        self._service_path = service
        self._host = host
        self._port = port
        self._broker = broker
        self._dry_run = bool(dry_run)
        self._require_arm = bool(require_arm_file)
        self._lock = RLock()
        self._session: Any = None
        self._service: Any = None
        self._positions: dict[str, int] = {}
        self._fills: list[Fill] = []
        self._next_local_seq = 1
        _audit("ctor",
               service=service, dry_run=self._dry_run,
               broker=broker, require_arm=self._require_arm,
               host=host, port=port)

    # ---------- lifecycle ----------
    def start(self) -> None:
        if self._dry_run:
            _audit("start_dry_run")
            return
        import blpapi  # noqa: PLC0415

        opts = blpapi.SessionOptions()
        opts.setServerHost(self._host)
        opts.setServerPort(self._port)
        self._session = blpapi.Session(opts)
        if not self._session.start():
            raise RuntimeError("BLPAPI Session.start() falhou para EMSX")
        if not self._session.openService(self._service_path):
            raise RuntimeError(f"Não abriu {self._service_path}")
        self._service = self._session.getService(self._service_path)
        _audit("start_live", service=self._service_path)

    def stop(self) -> None:
        if self._session is not None:
            try:
                self._session.stop()
            except Exception:
                pass
        _audit("stop", dry_run=self._dry_run)

    # ---------- submit ----------
    def submit_order(self, order: Order) -> Fill:
        self._validate_order(order)

        if self._require_arm and not self._dry_run:
            arm = read_arm_state()
            if not arm.armed:
                _audit("submit_blocked_not_armed", order=_order_to_dict(order))
                raise PermissionError(
                    "EMSX não está armed (use o dashboard para armar antes "
                    "de enviar ordens)."
                )

        emsx_fields = _order_to_emsx_fields(order, self._broker)

        if self._dry_run:
            _audit("submit_dry_run",
                   service=self._service_path,
                   order=_order_to_dict(order),
                   emsx_fields=emsx_fields)
            return self._make_local_fill(order, kind="DRY_RUN")

        return self._send_real(order, emsx_fields)

    def cancel_order(self, order_id: str) -> bool:
        # TODO: CancelRoute via EMSX_SEQUENCE.
        _audit("cancel_not_implemented", order_id=order_id)
        return False

    def get_position(self, ticker: str) -> int:
        with self._lock:
            return self._positions.get(ticker, 0)

    def current_positions(self) -> dict[str, int]:
        with self._lock:
            return {t: q for t, q in self._positions.items() if q != 0}

    # ---------- internos ----------
    def _validate_order(self, order: Order) -> None:
        if not order.ticker or not isinstance(order.ticker, str):
            raise ValueError(f"Order.ticker inválido: {order.ticker!r}")
        if order.side not in (OrderSide.BUY, OrderSide.SELL):
            raise ValueError(f"Order.side inválido: {order.side!r}")
        if not isinstance(order.quantity, int) or order.quantity <= 0:
            raise ValueError(f"Order.quantity deve ser int positivo: {order.quantity!r}")
        if order.order_type not in (OrderType.MARKET, OrderType.LIMIT):
            raise ValueError(f"Order.order_type inválido: {order.order_type!r}")
        if order.order_type is OrderType.LIMIT and order.limit_price is None:
            raise ValueError("LIMIT order requer limit_price")

    def _send_real(self, order: Order, fields: dict) -> Fill:
        # _TODO_FILL_TRACKING: assinar `//blp/emsx.{env}/order` para
        # receber events de status (NEW, FILLED, CANCELLED). Aqui usamos
        # apenas a resposta síncrona com EMSX_SEQUENCE.
        import blpapi  # noqa: PLC0415

        if self._service is None:
            raise RuntimeError("EMSX session não iniciada — chame start()")
        request = self._service.createRequest("CreateOrderAndRouteEx")
        for k, v in fields.items():
            request.set(k, v)
        cid = self._session.sendRequest(request)
        _audit("submit_sent",
               service=self._service_path,
               order=_order_to_dict(order),
               emsx_fields=fields, cid=str(cid))

        emsx_seq: int | None = None
        deadline = datetime.now(timezone.utc) + timedelta(seconds=30)
        while datetime.now(timezone.utc) < deadline:
            event = self._session.nextEvent(500)
            if event.eventType() in (blpapi.Event.PARTIAL_RESPONSE,
                                      blpapi.Event.RESPONSE):
                for msg in event:
                    if msg.hasElement("EMSX_SEQUENCE"):
                        emsx_seq = int(msg.getElementAsInteger("EMSX_SEQUENCE"))
                if event.eventType() == blpapi.Event.RESPONSE:
                    break

        if emsx_seq is None:
            _audit("submit_timeout", order=_order_to_dict(order))
            raise RuntimeError("EMSX não retornou EMSX_SEQUENCE em 30s")

        _audit("submit_acked", emsx_seq=emsx_seq, order=_order_to_dict(order))
        return self._make_local_fill(order, kind="EMSX_ACK", emsx_seq=emsx_seq)

    def _make_local_fill(
        self, order: Order, *, kind: str, emsx_seq: int | None = None,
    ) -> Fill:
        with self._lock:
            order_id = (
                f"EMSX-{emsx_seq}" if emsx_seq is not None
                else f"EMSX-DRY-{self._next_local_seq:08d}"
            )
            self._next_local_seq += 1
            signed_qty = order.quantity if order.side is OrderSide.BUY else -order.quantity
            self._positions[order.ticker] = self._positions.get(order.ticker, 0) + signed_qty
            price = order.reference_price if order.reference_price else 0.0
            fill = Fill(
                order_id=order_id, ticker=order.ticker, side=order.side,
                quantity=order.quantity, price=float(price),
                timestamp=datetime.now(timezone.utc),
                strategy_id=order.strategy_id,
            )
            self._fills.append(fill)
        _audit("fill_recorded", kind=kind, fill=_fill_to_dict(fill))
        return fill


def _order_to_emsx_fields(order: Order, broker: str) -> dict[str, Any]:
    side = "BUY" if order.side is OrderSide.BUY else "SELL"
    fields = {
        "EMSX_TICKER": order.ticker,
        "EMSX_SIDE": side,
        "EMSX_AMOUNT": int(order.quantity),
        "EMSX_ORDER_TYPE": ("MKT" if order.order_type is OrderType.MARKET else "LMT"),
        "EMSX_TIF": DEFAULT_TIF,
        "EMSX_HAND_INSTRUCTION": DEFAULT_HAND_INST,
        "EMSX_BROKER": broker,
    }
    if order.order_type is OrderType.LIMIT and order.limit_price is not None:
        fields["EMSX_LIMIT_PRICE"] = float(order.limit_price)
    return fields


def _order_to_dict(order: Order) -> dict[str, Any]:
    return {
        "ticker": order.ticker, "side": order.side.value,
        "quantity": order.quantity, "order_type": order.order_type.value,
        "limit_price": order.limit_price,
        "reference_price": order.reference_price,
        "strategy_id": order.strategy_id,
    }


def _fill_to_dict(fill: Fill) -> dict[str, Any]:
    return {
        "order_id": fill.order_id, "ticker": fill.ticker,
        "side": fill.side.value, "quantity": fill.quantity,
        "price": fill.price, "timestamp": fill.timestamp.isoformat(),
        "strategy_id": fill.strategy_id,
    }
