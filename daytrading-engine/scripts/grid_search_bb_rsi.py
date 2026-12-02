"""Grid search dos parâmetros da BollingerRSIStrategy em WDOA + XBA.

Usa cache de bars já populado (não consome quota Bloomberg). Roda cada
combinação isolada (sem outras estratégias) para comparar honestamente.

Saída:
- `report.txt` — leaderboard ordenado por Sharpe net e por P&L net
- `grid_results.csv` — todas as combinações com métricas

Métricas reportadas: P&L net, Sharpe anual, Profit Factor, win rate,
drawdown, n trades. P&L é com sizer fixo de 1 contrato (compara edge,
não tamanho).
"""
from __future__ import annotations

import argparse
import csv
import itertools
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics.report import build_report                        # noqa: E402
from backtest import Backtester, BacktestConfig                  # noqa: E402
from backtest.sizer import FixedContractSizer                    # noqa: E402
from config.instruments import default_instruments               # noqa: E402
from config.markets import default_markets                       # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed      # noqa: E402
from data.ingestion.bus import MarketDataBus                     # noqa: E402
from data.ingestion.cache import IntradayCache                   # noqa: E402
from data.ingestion.feed import MockBloombergFeed                # noqa: E402
from strategies.bollinger_rsi import BollingerRSIStrategy        # noqa: E402


# Grid: 3 × 3 × 2 × 2 = 36 combinações por ticker
GRID = {
    "ma_period":      [30, 50, 90],
    "bb_std":         [1.5, 2.0, 2.5],
    "rsi_period":     [7, 14],
    "rsi_overbought": [70.0, 75.0],
}
RSI_OVERSOLD_FROM_OB = lambda ob: 100.0 - ob          # noqa: E731  (simétrico)


def _parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, help="YYYY-MM-DD")
    p.add_argument("--end", required=True, help="YYYY-MM-DD (exclusivo)")
    p.add_argument("--tickers", nargs="+", default=["WDOA Curncy", "XBA Index"])
    p.add_argument("--starting-aum", type=float, default=1_000_000.0)
    p.add_argument("--out", required=True, help="Diretório de saída")
    p.add_argument("--mock", action="store_true",
                   help="Usa MockBloombergFeed (cache deve ter dados).")
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=8194)
    return p.parse_args()


def _run_one(
    ticker: str,
    params: dict,
    feed,
    instruments,
    markets,
    cache,
    start_dt: datetime,
    end_dt: datetime,
    starting_aum: float,
):
    strat = BollingerRSIStrategy(
        ticker=ticker,
        strategy_id="bollinger_rsi_grid",
        ma_period=params["ma_period"],
        bb_std=params["bb_std"],
        rsi_period=params["rsi_period"],
        rsi_overbought=params["rsi_overbought"],
        rsi_oversold=RSI_OVERSOLD_FROM_OB(params["rsi_overbought"]),
    )
    bt = Backtester(
        feed, instruments, [strat],
        sizer=FixedContractSizer(contracts=1),
        cache=cache, markets=markets,
    )
    result = bt.run([ticker], start=start_dt, end=end_dt,
                     config=BacktestConfig(starting_aum=starting_aum))
    report = build_report(result, instruments)
    if not report.trades:
        return {"n_trades": 0, "pnl_net": 0.0, "sharpe": 0.0,
                "profit_factor": 0.0, "win_rate": 0.0, "max_dd": 0.0}
    ts = report.overall_trades
    rs = report.overall_returns
    return {
        "n_trades": ts.n_trades,
        "pnl_net": sum(t.pnl_net for t in report.trades),
        "sharpe": rs.sharpe_annual,
        "profit_factor": ts.profit_factor or 0.0,
        "win_rate": ts.win_rate,
        "max_dd": rs.max_drawdown,
    }


def main():
    args = _parse_args()
    start_dt = datetime.combine(date.fromisoformat(args.start), time.min,
                                 tzinfo=timezone.utc)
    end_dt = datetime.combine(date.fromisoformat(args.end), time.min,
                              tzinfo=timezone.utc)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    instruments = default_instruments()
    markets = default_markets()
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus) if args.mock else \
        RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()

    keys = list(GRID.keys())
    combos = list(itertools.product(*[GRID[k] for k in keys]))
    print(f"Grid: {len(combos)} combinações × {len(args.tickers)} tickers "
          f"= {len(combos)*len(args.tickers)} runs")

    cache = IntradayCache()
    rows: list[dict] = []
    for ticker in args.tickers:
        print(f"\n=== {ticker} ===")
        for i, combo in enumerate(combos, 1):
            params = dict(zip(keys, combo))
            metrics = _run_one(ticker, params, feed, instruments, markets,
                                cache, start_dt, end_dt, args.starting_aum)
            row = {"ticker": ticker, **params, **metrics}
            rows.append(row)
            print(f"  [{i:02d}/{len(combos)}] ma={params['ma_period']:>3d} "
                  f"bb={params['bb_std']:.1f} rsi={params['rsi_period']:>2d} "
                  f"ob={params['rsi_overbought']:.0f} → "
                  f"n={metrics['n_trades']:>4d} pnl={metrics['pnl_net']:>+9.2f} "
                  f"sharpe={metrics['sharpe']:+.2f} pf={metrics['profit_factor']:.2f}")

    feed.stop()

    # CSV
    csv_path = out / "grid_results.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        if rows:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    # Leaderboard por ticker
    lines = ["BollingerRSI grid search\n", "=" * 70 + "\n"]
    for ticker in args.tickers:
        sub = [r for r in rows if r["ticker"] == ticker]
        sub.sort(key=lambda r: r["sharpe"], reverse=True)
        lines.append(f"\n--- {ticker} TOP 5 (Sharpe net) ---\n")
        for r in sub[:5]:
            lines.append(
                f"  ma={r['ma_period']:>3d} bb={r['bb_std']:.1f} "
                f"rsi={r['rsi_period']:>2d} ob={r['rsi_overbought']:.0f} "
                f"→ n={r['n_trades']:>4d}  pnl={r['pnl_net']:>+9.2f}  "
                f"sharpe={r['sharpe']:+.2f}  pf={r['profit_factor']:.2f}  "
                f"wr={r['win_rate']*100:.1f}%\n"
            )
        sub.sort(key=lambda r: r["pnl_net"], reverse=True)
        lines.append(f"\n--- {ticker} TOP 5 (P&L net) ---\n")
        for r in sub[:5]:
            lines.append(
                f"  ma={r['ma_period']:>3d} bb={r['bb_std']:.1f} "
                f"rsi={r['rsi_period']:>2d} ob={r['rsi_overbought']:.0f} "
                f"→ n={r['n_trades']:>4d}  pnl={r['pnl_net']:>+9.2f}  "
                f"sharpe={r['sharpe']:+.2f}  pf={r['profit_factor']:.2f}  "
                f"wr={r['win_rate']*100:.1f}%\n"
            )

    report = "".join(lines)
    print("\n" + report)
    (out / "report.txt").write_text(report, encoding="utf-8")
    print(f"\nArquivos salvos em {out}")


if __name__ == "__main__":
    main()
