"""Extração de trades fechados a partir de fills do backtester.

Um `Trade` é um round-trip: entrada (BUY/SELL) + saída oposta. Para
day-trade puro (invariante do sistema), todo round-trip fecha no mesmo
dia, e o motor força flatten-at-EOD se necessário.

Algoritmo: percorre fills em ordem por (ticker, ts). Mantém posição
acumulada por ticker e pares (entry_fill, exit_fill). Quando posição
atinge zero, fecha o trade. Posições piramidadas usam FIFO.

Atribuição de estratégia: quando um exit é gerado pelo `__flatten_eod__`,
o trade fica atribuído à estratégia da entrada — o flatten é só
mecanismo, não decisão.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime

from execution.base import Fill, OrderSide

FLATTEN_STRATEGY_ID = "__flatten_eod__"


@dataclass(frozen=True)
class Trade:
    ticker: str
    side: str                # 'long' / 'short'
    quantity: int
    entry_price: float
    exit_price: float
    entry_ts: datetime
    exit_ts: datetime
    pnl: float               # bruto, em currency local (× point_value)
    fees: float              # soma de fees entrada + saída
    strategy_id: str         # da entrada
    holding_seconds: float
    # MFE / MAE em currency local (P&L hipotético máximo favorável/adverso
    # durante a vida do trade). None quando bars intra-trade não estão
    # disponíveis no momento da extração.
    mfe: float | None = None
    mae: float | None = None

    @property
    def pnl_net(self) -> float:
        return self.pnl - self.fees

    @property
    def is_win(self) -> bool:
        return self.pnl_net > 0


def compute_mfe_mae(
    trade: Trade,
    bars: list,
    point_value: float,
) -> tuple[float, float]:
    """Calcula MFE e MAE para um trade dado bars (com high/low) cobrindo
    [entry_ts, exit_ts]. Retorna (mfe, mae) em currency local.

    LONG  → mfe = max(high - entry) × pv × qty
            mae = min(low - entry)  × pv × qty
    SHORT → mfe = max(entry - low)  × pv × qty
            mae = min(entry - high) × pv × qty"""
    in_window = [b for b in bars
                 if trade.entry_ts <= b.ts_open <= trade.exit_ts
                 and b.ticker == trade.ticker]
    if not in_window:
        return 0.0, 0.0
    if trade.side == "long":
        mfe_pts = max((b.high - trade.entry_price) for b in in_window)
        mae_pts = min((b.low - trade.entry_price) for b in in_window)
    else:
        mfe_pts = max((trade.entry_price - b.low) for b in in_window)
        mae_pts = min((trade.entry_price - b.high) for b in in_window)
    return (mfe_pts * point_value * trade.quantity,
            mae_pts * point_value * trade.quantity)


def compute_max_margin_brl(
    fills: list[Fill],
    instruments,                          # dict[str, InstrumentSpec]
) -> tuple[float, datetime | None]:
    """Reconstrói posições ao longo da linha de tempo dos fills e retorna
    a maior margem (R$) consumida em qualquer instante.

    Aproximação: usa o último `fill.price` de cada ticker como preço
    corrente. Não considera mark-to-market entre fills (preciso suficiente
    pra ranking de risco em backtests).

    Margem por contrato = price × point_value × margin_pct_daytrade.
    Total = soma sobre tickers com posição != 0.
    """
    if not fills:
        return 0.0, None
    pos: dict[str, int] = {}
    last_price: dict[str, float] = {}
    max_margin = 0.0
    max_ts: datetime | None = None
    for f in sorted(fills, key=lambda x: x.timestamp):
        last_price[f.ticker] = float(f.price)
        delta = f.quantity if f.side is OrderSide.BUY else -f.quantity
        pos[f.ticker] = pos.get(f.ticker, 0) + delta
        margin = 0.0
        for ticker, qty in pos.items():
            if qty == 0 or ticker not in last_price:
                continue
            spec = instruments.get(ticker)
            if spec is None:
                continue
            margin += (abs(qty) * last_price[ticker]
                        * spec.point_value * spec.margin_pct_daytrade)
        if margin > max_margin:
            max_margin = margin
            max_ts = f.timestamp
    return max_margin, max_ts


def extract_open_legs(
    fills: list[Fill],
    point_values: dict[str, float],
    last_prices: dict[str, float],
) -> list[dict]:
    """Reduz fills em **legs abertas** (não pareadas) por (ticker, run).

    Retorna lista de dicts: {ticker, side, qty, entry_price, entry_ts,
    strategy_id, current_price, unrealized_pnl}. Útil pra dashboard
    mostrar trades em aberto e P&L unrealized em tempo real.
    """
    if not fills:
        return []
    groups: dict[tuple[str, str | None], list[Fill]] = defaultdict(list)
    for f in fills:
        groups[(f.ticker, f.paper_run_id)].append(f)

    out: list[dict] = []
    for (ticker, _run_id), gfills in groups.items():
        gfills.sort(key=lambda f: f.timestamp)
        open_legs: deque[Fill] = deque()
        open_side: str | None = None
        for fill in gfills:
            side = "long" if fill.side is OrderSide.BUY else "short"
            if not open_legs or open_side == side:
                open_legs.append(fill)
                open_side = side
                continue
            # lado oposto: reduz legs FIFO
            remaining = fill.quantity
            while remaining > 0 and open_legs:
                leg = open_legs[0]
                close_qty = min(leg.quantity, remaining)
                if close_qty == leg.quantity:
                    open_legs.popleft()
                else:
                    open_legs[0] = _shrink_fill(leg, leg.quantity - close_qty)
                remaining -= close_qty
            if remaining > 0:
                open_legs.append(_shrink_fill(fill, remaining))
                open_side = side
            elif not open_legs:
                open_side = None
        # Materializa legs abertas restantes
        pv = point_values.get(ticker, 1.0)
        cur_price = last_prices.get(ticker)
        for leg in open_legs:
            entry = float(leg.price)
            if cur_price is not None and pv > 0:
                if open_side == "long":
                    upnl = (cur_price - entry) * leg.quantity * pv
                else:
                    upnl = (entry - cur_price) * leg.quantity * pv
            else:
                upnl = 0.0
            out.append({
                "ticker": ticker,
                "side": open_side or "long",
                "qty": int(leg.quantity),
                "entry_price": entry,
                "entry_ts": leg.timestamp.isoformat(),
                "strategy_id": leg.strategy_id or "?",
                "current_price": float(cur_price) if cur_price is not None else None,
                "unrealized_pnl": float(upnl),
            })
    out.sort(key=lambda r: r["entry_ts"])
    return out


def extract_trades(
    fills: list[Fill],
    point_values: dict[str, float],
) -> list[Trade]:
    """Reduz lista de fills em trades round-trip por ticker (FIFO).

    Agrupa por (ticker, paper_run_id) — fills de paper-runs diferentes não
    se cruzam, evitando trades fantasma quando um run é abortado sem
    flatten. Fills sem `paper_run_id` (legado/backtest) caem todos no
    mesmo grupo `None` e mantêm o comportamento histórico.
    """
    if not fills:
        return []
    groups: dict[tuple[str, str | None], list[Fill]] = defaultdict(list)
    for f in fills:
        groups[(f.ticker, f.paper_run_id)].append(f)
    out: list[Trade] = []
    for (ticker, _run_id), group_fills in groups.items():
        group_fills.sort(key=lambda f: f.timestamp)
        out.extend(_extract_for_ticker(
            ticker, group_fills, point_values.get(ticker, 1.0),
        ))
    out.sort(key=lambda t: t.exit_ts)
    return out


def _extract_for_ticker(
    ticker: str, fills: list[Fill], point_value: float,
) -> list[Trade]:
    open_legs: deque[Fill] = deque()       # fills abertos (mesmo lado)
    open_side: str | None = None           # "long" / "short"
    trades: list[Trade] = []

    for fill in fills:
        side = "long" if fill.side is OrderSide.BUY else "short"
        # Posição aberta — mesmo lado: piramida.
        if not open_legs or open_side == side:
            open_legs.append(fill)
            open_side = side
            continue

        # Lado oposto: fecha legs FIFO até esgotar quantidade do exit.
        remaining = fill.quantity
        exit_price = fill.price
        exit_ts = fill.timestamp
        while remaining > 0 and open_legs:
            leg = open_legs[0]
            close_qty = min(leg.quantity, remaining)
            pnl_per_unit = (
                exit_price - leg.price if open_side == "long"
                else leg.price - exit_price
            )
            pnl = pnl_per_unit * close_qty * point_value
            # Fees prorata: cada leg traz sua fee proporcional ao qty fechado;
            # exit traz fee prorata da quantidade fechada.
            entry_fee = leg.fees * (close_qty / leg.quantity)
            exit_fee = fill.fees * (close_qty / fill.quantity)
            trade = Trade(
                ticker=ticker,
                side=open_side or side,
                quantity=close_qty,
                entry_price=leg.price,
                exit_price=exit_price,
                entry_ts=leg.timestamp,
                exit_ts=exit_ts,
                pnl=pnl,
                fees=entry_fee + exit_fee,
                strategy_id=leg.strategy_id or "?",
                holding_seconds=(exit_ts - leg.timestamp).total_seconds(),
            )
            trades.append(trade)
            remaining -= close_qty
            if close_qty == leg.quantity:
                open_legs.popleft()
            else:
                # Encolhe a leg restante.
                open_legs[0] = _shrink_fill(leg, leg.quantity - close_qty)
        if remaining > 0:
            # Inverteu a posição — abre novo trade no lado oposto com o resto.
            new_open = _shrink_fill(fill, remaining)
            open_legs.append(new_open)
            open_side = side
        elif not open_legs:
            open_side = None

    return trades


def _shrink_fill(fill: Fill, new_qty: int) -> Fill:
    """Retorna um Fill com quantity reduzida e fees prorata."""
    if new_qty == fill.quantity:
        return fill
    ratio = new_qty / fill.quantity
    return Fill(
        order_id=fill.order_id,
        ticker=fill.ticker,
        side=fill.side,
        quantity=new_qty,
        price=fill.price,
        timestamp=fill.timestamp,
        fees=fill.fees * ratio,
        strategy_id=fill.strategy_id,
    )
