"""Grid search dos parâmetros da FibonacciRetracementStrategy.

Varia: swing_window × entry_levels × exit_level. Sizer fixo de 1 contrato
para comparar edge limpo (sem o signal-multiplier do VolTarget).

Saída:
- `report.txt` — TOP 5 por Sharpe e por P&L em cada ticker
- `grid_results.csv` — todas as combinações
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
from strategies.fibonacci import FibonacciRetracementStrategy    # noqa: E402


GRID_WINDOW = [30, 60, 90, 120]
GRID_ENTRY = [
    (0.382, 0.500),    # raso (mais sinais)
    (0.500, 0.618),    # médio
    (0.618, 0.786),    # profundo (default)
    (0.382, 0.618),    # misto: raso + médio
]
GRID_EXIT = [0.236, 0.382, 0.500]


def _parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--tickers", nargs="+", default=["WDOA Curncy", "XBA Index"])
    p.add_argument("--starting-aum", type=float, default=1_000_000.0)
    p.add_argument("--out", required=True)
    p.add_argument("--mock", action="store_true")
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=8194)
    return p.parse_args()


def _run_one(ticker, window, entry, exit_lvl, feed, instruments, markets,
              cache, start_dt, end_dt, starting_aum):
    strat = FibonacciRetracementStrategy(
        ticker=ticker,
        strategy_id="fib_grid",
        swing_window=window,
        entry_levels=entry,
        exit_level=exit_lvl,
    )
    bt = Backtester(
        feed, instruments, [strat],
        sizer=FixedContractSizer(contracts=1),
        cache=cache, markets=markets,
    )
    result = bt.run([ticker], start=start_dt, end=end_dt,
                     config=BacktestConfig(starting_aum=starting_aum))
    rep = build_report(result, instruments)
    if not rep.trades:
        return {"n_trades": 0, "pnl_net": 0.0, "sharpe": 0.0,
                "profit_factor": 0.0, "win_rate": 0.0, "max_dd": 0.0}
    return {
        "n_trades": rep.overall_trades.n_trades,
        "pnl_net": sum(t.pnl_net for t in rep.trades),
        "sharpe": rep.overall_returns.sharpe_annual,
        "profit_factor": rep.overall_trades.profit_factor or 0.0,
        "win_rate": rep.overall_trades.win_rate,
        "max_dd": rep.overall_returns.max_drawdown,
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

    combos = [
        (w, e, x) for w, e, x in itertools.product(
            GRID_WINDOW, GRID_ENTRY, GRID_EXIT
        )
        if x < min(e)            # exit deve ficar abaixo do menor entry
    ]
    print(f"Grid: {len(combos)} combinações × {len(args.tickers)} tickers "
          f"= {len(combos)*len(args.tickers)} runs")

    cache = IntradayCache()
    rows = []
    for ticker in args.tickers:
        print(f"\n=== {ticker} ===")
        for i, (w, entry, ex) in enumerate(combos, 1):
            metrics = _run_one(ticker, w, entry, ex, feed, instruments,
                                markets, cache, start_dt, end_dt,
                                args.starting_aum)
            row = {
                "ticker": ticker, "swing_window": w,
                "entry_low": entry[0], "entry_high": entry[1],
                "exit_level": ex, **metrics,
            }
            rows.append(row)
            print(f"  [{i:02d}/{len(combos)}] w={w:>3d} entry={entry} "
                  f"exit={ex:.3f} → n={metrics['n_trades']:>4d} "
                  f"pnl={metrics['pnl_net']:>+9.2f} "
                  f"sharpe={metrics['sharpe']:+.2f} "
                  f"pf={metrics['profit_factor']:.2f} "
                  f"wr={metrics['win_rate']*100:.1f}%")
    feed.stop()

    csv_path = out / "grid_results.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        if rows:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    lines = ["Fibonacci grid search\n", "=" * 70 + "\n"]
    for ticker in args.tickers:
        sub = [r for r in rows if r["ticker"] == ticker]
        sub.sort(key=lambda r: r["sharpe"], reverse=True)
        lines.append(f"\n--- {ticker} TOP 5 (Sharpe) ---\n")
        for r in sub[:5]:
            lines.append(
                f"  w={r['swing_window']:>3d} "
                f"entry=({r['entry_low']:.3f},{r['entry_high']:.3f}) "
                f"exit={r['exit_level']:.3f} → "
                f"n={r['n_trades']:>4d}  pnl={r['pnl_net']:>+9.2f}  "
                f"sharpe={r['sharpe']:+.2f}  pf={r['profit_factor']:.2f}  "
                f"wr={r['win_rate']*100:.1f}%\n"
            )
        sub.sort(key=lambda r: r["pnl_net"], reverse=True)
        lines.append(f"\n--- {ticker} TOP 5 (P&L) ---\n")
        for r in sub[:5]:
            lines.append(
                f"  w={r['swing_window']:>3d} "
                f"entry=({r['entry_low']:.3f},{r['entry_high']:.3f}) "
                f"exit={r['exit_level']:.3f} → "
                f"n={r['n_trades']:>4d}  pnl={r['pnl_net']:>+9.2f}  "
                f"sharpe={r['sharpe']:+.2f}  pf={r['profit_factor']:.2f}  "
                f"wr={r['win_rate']*100:.1f}%\n"
            )

    report = "".join(lines)
    print("\n" + report)
    (out / "report.txt").write_text(report, encoding="utf-8")
    print(f"\nSalvo em {out}")


if __name__ == "__main__":
    main()
