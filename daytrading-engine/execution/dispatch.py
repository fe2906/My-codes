"""Função pura `dispatch_signal` — usado pelo runner e potencialmente por
qualquer outro motor (ex.: simulador live). Aplica todas as travas em
ordem e despacha a ordem se aprovada.

Ordem de avaliação:
1. **MetaPipeline** — filtro do meta-modelo (López de Prado): se a
   probabilidade do signal "vencer" < threshold, descarta antes de qualquer
   trava de risco.
2. **FlattenScheduler** — se o mercado já flateou hoje, signal de entrada é bloqueado.
3. **RiskOverlay** — limites duros: max position, drawdown kill, loss streak,
   vol circuit breaker.
4. **Sizer** — converte signal em delta de contratos.
5. **Submit** — `OrderRouter` executa via PaperExecutor (ou EMSXExecutor em LIVE).

FLAT é tratado à parte — fechar posição é sempre permitido (sai sem passar
pelo meta nem pelo overlay). Se posição já é zero, nada acontece.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from backtest.sizer import PositionSizer
from execution.base import Fill, Order, OrderSide, OrderType
from execution.router import OrderRouter
from meta.pipeline import MetaPipeline
from risk.flatten_scheduler import FlattenScheduler
from risk.overlay import OverlayDecision, RiskOverlay
from strategies.base import Signal, SignalType


@dataclass(frozen=True)
class DispatchResult:
    fill: Fill | None
    blocked: bool
    block_reason: str | None
    block_detail: str | None = None


def dispatch_signal(
    signal: Signal,
    *,
    bar_close: float,
    bar_ts: datetime,
    router: OrderRouter,
    sizer: PositionSizer,
    flatten_sched: FlattenScheduler | None = None,
    overlay: RiskOverlay | None = None,
    meta_filter: MetaPipeline | None = None,
    target_price: float | None = None,
    slippage_pts: dict[str, float] | None = None,
) -> DispatchResult:
    """`target_price` (opcional): preço de referência do ticker do
    signal — usado quando o bar que disparou pertence a outro ticker
    (pair trading). Sem isso, fallback é `bar_close`.

    `slippage_pts` (opcional): por-ticker em pontos. BUY paga +slip; SELL
    recebe -slip. Modela cruzar o spread em market order."""
    cur = router.position(signal.target_ticker)

    if signal.signal is SignalType.FLAT:
        if cur == 0:
            return DispatchResult(None, False, None)
        delta = -cur
    else:
        # Trava 0: meta-modelo (filtro suave, antes das travas de risco).
        if meta_filter is not None:
            prob = meta_filter.predict_proba(signal)
            if prob < meta_filter.threshold:
                return DispatchResult(None, True, "meta_low_proba",
                                       f"prob={prob:.3f} < {meta_filter.threshold}")
        # Trava 1: flatten scheduler.
        if flatten_sched is not None and flatten_sched.is_blocked(signal.target_ticker):
            return DispatchResult(None, True, "flatten_blocked",
                                   f"{signal.target_ticker} flateado hoje")
        # Trava 2: risk overlay.
        if overlay is not None:
            ov = overlay.evaluate(signal)
            if ov.decision is OverlayDecision.BLOCK:
                code = ov.reason.code if ov.reason else "blocked"
                detail = ov.reason.detail if ov.reason else None
                return DispatchResult(None, True, code, detail)

        target = sizer.target_position(signal, cur)
        delta = target - cur
        if delta == 0:
            return DispatchResult(None, False, None)

    side = OrderSide.BUY if delta > 0 else OrderSide.SELL
    price_ref = target_price if target_price is not None else bar_close
    if slippage_pts:
        slip = slippage_pts.get(signal.target_ticker, 0.0)
        if slip:
            price_ref = price_ref + slip if side is OrderSide.BUY else price_ref - slip
    order = Order(
        ticker=signal.target_ticker, side=side, quantity=abs(delta),
        order_type=OrderType.MARKET, reference_price=price_ref,
        strategy_id=signal.strategy_id,
    )
    fill = router.submit(order)
    # Override timestamp para a hora do bar (event-driven).
    fill_at_bar = replace(fill, timestamp=bar_ts)
    return DispatchResult(fill_at_bar, False, None)
