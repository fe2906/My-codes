"""Relatório consolidado de um BacktestResult: trades + métricas + figuras."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from analytics.metrics import ReturnStats, TradeStats, return_stats, trade_stats
from analytics.trade import Trade, extract_trades
from backtest.result import BacktestResult
from config.instruments import InstrumentSpec


@dataclass
class StrategyReport:
    strategy_id: str
    trade_stats: TradeStats
    total_pnl_net: float
    n_trades: int


@dataclass
class BacktestReport:
    result: BacktestResult
    trades: list[Trade]
    overall_trades: TradeStats
    overall_returns: ReturnStats
    by_strategy: list[StrategyReport] = field(default_factory=list)


def build_report(
    result: BacktestResult,
    instruments: dict[str, InstrumentSpec],
) -> BacktestReport:
    point_values = {t: spec.point_value for t, spec in instruments.items()}
    trades = extract_trades(result.fills, point_values)

    # Retornos diários: combinar realized e fees na mesma chave de data.
    days = set(result.realized_by_day) | set(result.fees_by_day)
    daily_pnl: dict[date, float] = {
        d: result.realized_by_day.get(d, 0.0) - result.fees_by_day.get(d, 0.0)
        for d in days
    }
    rets = return_stats(daily_pnl, starting_aum=result.starting_aum)
    overall = trade_stats(trades)

    # Por estratégia (filtra `__flatten_eod__` para não poluir).
    by_strat: list[StrategyReport] = []
    grouped: dict[str, list[Trade]] = {}
    for t in trades:
        if t.strategy_id == "__flatten_eod__":
            continue
        grouped.setdefault(t.strategy_id, []).append(t)
    for sid, ts in sorted(grouped.items()):
        stat = trade_stats(ts)
        by_strat.append(StrategyReport(
            strategy_id=sid,
            trade_stats=stat,
            total_pnl_net=sum(t.pnl_net for t in ts),
            n_trades=len(ts),
        ))

    return BacktestReport(
        result=result,
        trades=trades,
        overall_trades=overall,
        overall_returns=rets,
        by_strategy=by_strat,
    )


def render_text_summary(report: BacktestReport) -> str:
    """Resumo em texto puro (útil para console e arquivo .txt)."""
    rs = report.overall_returns
    ts = report.overall_trades
    lines: list[str] = []
    lines.append("=" * 70)
    lines.append("RELATÓRIO DE BACKTEST")
    lines.append("=" * 70)
    lines.append(f"Sessões:           {rs.n_days}")
    lines.append(f"Starting AUM:      R$ {report.result.starting_aum:,.2f}")
    lines.append(f"Final equity:      R$ {rs.final_equity:,.2f}")
    lines.append(f"Total P&L (net):   R$ {rs.total_pnl:+,.2f}")
    lines.append(f"Sharpe (anual):    {rs.sharpe_annual:+.3f}")
    lines.append(f"Sortino (anual):   {rs.sortino_annual:+.3f}")
    lines.append(f"Max drawdown:      R$ {rs.max_drawdown:+,.2f} ({rs.max_drawdown_pct:+.2%})")
    lines.append("")
    lines.append("--- TRADES (consolidado) ---")
    lines.append(f"N trades:          {ts.n_trades}")
    lines.append(f"Wins / Losses:     {ts.n_wins} / {ts.n_losses}")
    lines.append(f"Win rate:          {ts.win_rate:.2%}")
    lines.append(f"Profit factor:     {ts.profit_factor:.3f}"
                 if ts.profit_factor != float('inf') else "Profit factor:     inf (sem losses)")
    lines.append(f"Expectancy:        R$ {ts.expectancy:+,.2f} / trade")
    lines.append(f"Avg win / loss:    R$ {ts.avg_win:+,.2f} / R$ {ts.avg_loss:+,.2f}")
    lines.append(f"Best / worst:      R$ {ts.best_trade:+,.2f} / R$ {ts.worst_trade:+,.2f}")
    lines.append(f"Quartis (Q1, med, Q3): "
                 f"R$ {ts.quartiles[0]:+,.2f} / R$ {ts.quartiles[1]:+,.2f} "
                 f"/ R$ {ts.quartiles[2]:+,.2f}")
    if ts.avg_holding_seconds > 0:
        lines.append(f"Holding médio:     {ts.avg_holding_seconds/60:.1f} min")
    lines.append("")
    lines.append("--- POR ESTRATÉGIA ---")
    for sr in report.by_strategy:
        lines.append(f"{sr.strategy_id}:")
        lines.append(f"  trades={sr.n_trades}  pnl_net=R$ {sr.total_pnl_net:+,.2f}  "
                     f"win_rate={sr.trade_stats.win_rate:.2%}  "
                     f"PF={sr.trade_stats.profit_factor:.2f}")
    lines.append("=" * 70)
    return "\n".join(lines)
