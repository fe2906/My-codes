"""Métricas de performance — Sharpe, Sortino, win rate, profit factor, drawdown.

Convenções:
- Sharpe e Sortino são calculados sobre **retornos diários** (no nosso caso,
  P&L diário / AUM_inicial). Retorno livre de risco assumido = 0 (day-trade
  intra-dia em BRL com SELIC ~ ruído pra horizontes curtos).
- Annualização: factor 252 (dias úteis B3).
- Max drawdown sobre a equity curve cumulativa.
- Win rate, profit factor, expectancy operam sobre **trades** (não bars).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from analytics.trade import Trade


@dataclass(frozen=True)
class TradeStats:
    n_trades: int
    n_wins: int
    n_losses: int
    win_rate: float                # n_wins / n_trades
    avg_win: float                 # média do P&L net dos vencedores
    avg_loss: float                # média do P&L net dos perdedores (negativo)
    profit_factor: float           # |sum(wins)| / |sum(losses)|
    expectancy: float              # média do P&L net (todos)
    avg_holding_seconds: float
    best_trade: float
    worst_trade: float
    quartiles: tuple[float, float, float]   # Q1, mediana, Q3 de P&L net


@dataclass(frozen=True)
class ReturnStats:
    n_days: int
    mean_daily_pnl: float
    std_daily_pnl: float
    sharpe_annual: float           # √252 × media/std
    sortino_annual: float          # √252 × media/std_negativos
    max_drawdown: float            # negativo (R$); equity cumulativa - peak
    max_drawdown_pct: float        # max_drawdown / starting_aum
    final_equity: float
    total_pnl: float


def trade_stats(trades: list[Trade]) -> TradeStats:
    if not trades:
        return TradeStats(0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
                          (0.0, 0.0, 0.0))
    pnls = [t.pnl_net for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    n_w, n_l = len(wins), len(losses)
    sum_w = sum(wins) if wins else 0.0
    sum_l = sum(losses) if losses else 0.0
    pf = (sum_w / abs(sum_l)) if sum_l < 0 else (
        float("inf") if sum_w > 0 else 0.0
    )
    avg_hold = sum(t.holding_seconds for t in trades) / len(trades)
    return TradeStats(
        n_trades=len(trades),
        n_wins=n_w,
        n_losses=n_l,
        win_rate=n_w / len(trades),
        avg_win=(sum_w / n_w) if n_w else 0.0,
        avg_loss=(sum_l / n_l) if n_l else 0.0,
        profit_factor=pf,
        expectancy=sum(pnls) / len(pnls),
        avg_holding_seconds=avg_hold,
        best_trade=max(pnls),
        worst_trade=min(pnls),
        quartiles=_quartiles(pnls),
    )


def return_stats(
    daily_pnl: dict[date, float],
    starting_aum: float,
    *,
    risk_free_daily: float = 0.0,
) -> ReturnStats:
    if not daily_pnl:
        return ReturnStats(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
                           starting_aum, 0.0)
    if starting_aum <= 0:
        raise ValueError("starting_aum deve ser positivo")
    days = sorted(daily_pnl)
    pnls = [daily_pnl[d] for d in days]
    n = len(pnls)

    mean_pnl = sum(pnls) / n
    var_pnl = sum((p - mean_pnl) ** 2 for p in pnls) / n
    std_pnl = math.sqrt(var_pnl) if var_pnl > 0 else 0.0

    # Retornos diários como pct do AUM inicial (proxy simples; refinamento
    # futuro: retorno pct sobre equity corrente).
    daily_rets = [p / starting_aum for p in pnls]
    excess = [r - risk_free_daily for r in daily_rets]
    mean_r = sum(excess) / n
    var_r = sum((r - mean_r) ** 2 for r in excess) / n
    std_r = math.sqrt(var_r) if var_r > 0 else 0.0
    sharpe = (math.sqrt(252) * mean_r / std_r) if std_r > 0 else 0.0

    neg = [r for r in excess if r < 0]
    if neg:
        std_neg = math.sqrt(sum(r ** 2 for r in neg) / len(neg))
        sortino = (math.sqrt(252) * mean_r / std_neg) if std_neg > 0 else 0.0
    else:
        sortino = float("inf") if mean_r > 0 else 0.0

    # Max drawdown sobre equity cumulativa.
    equity = starting_aum
    peak = equity
    max_dd = 0.0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        dd = equity - peak
        if dd < max_dd:
            max_dd = dd

    return ReturnStats(
        n_days=n,
        mean_daily_pnl=mean_pnl,
        std_daily_pnl=std_pnl,
        sharpe_annual=sharpe,
        sortino_annual=sortino,
        max_drawdown=max_dd,
        max_drawdown_pct=max_dd / starting_aum,
        final_equity=equity,
        total_pnl=sum(pnls),
    )


def _quartiles(values: list[float]) -> tuple[float, float, float]:
    if not values:
        return (0.0, 0.0, 0.0)
    s = sorted(values)
    n = len(s)
    return (_percentile(s, 0.25), _percentile(s, 0.50), _percentile(s, 0.75))


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    lo = int(math.floor(k))
    hi = int(math.ceil(k))
    if lo == hi:
        return sorted_vals[lo]
    frac = k - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac
