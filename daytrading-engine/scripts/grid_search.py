"""Grid search de parâmetros da `MeanReversionPairsStrategy`.

Itera combinações sobre parâmetros importantes (entry_sigma, exit_sigma,
lookback_bars, max_half_life_bars), roda backtest para cada uma e
reporta métricas. Usa cache (sem novo consumo Bloomberg).

Default: 36 combinações sobre os 3 meses cacheados. Saída: CSV ordenado
por Sharpe descendente.

Uso:
    python scripts/grid_search.py --start 2026-02-03 --end 2026-05-02 \\
        --out backtests/grid_2026-q1
"""
from __future__ import annotations

import argparse
import itertools
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics.report import build_report                              # noqa: E402
from backtest import Backtester, BacktestConfig                        # noqa: E402
from config.instruments import default_instruments                     # noqa: E402
from config.markets import default_markets                             # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed            # noqa: E402
from data.ingestion.bus import MarketDataBus                           # noqa: E402
from data.ingestion.cache import IntradayCache                         # noqa: E402
from data.ingestion.feed import MockBloombergFeed                      # noqa: E402
from strategies.mean_reversion import MeanReversionPairsStrategy       # noqa: E402


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--ticker-a", default="XBA Index")
    p.add_argument("--ticker-b", default="WDOA Curncy")
    p.add_argument("--starting-aum", type=float, default=100_000.0)
    p.add_argument("--out", required=True)
    p.add_argument("--mock", action="store_true",
                   help="Mock feed; cache deve estar populado.")
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=8194)
    return p.parse_args()


def main() -> int:
    args = _parse_args()
    start_dt = datetime.combine(date.fromisoformat(args.start), time.min,
                                 tzinfo=timezone.utc)
    end_dt = datetime.combine(date.fromisoformat(args.end), time.min,
                              tzinfo=timezone.utc)

    # Grid (36 combinações).
    grid_entry = [1.5, 2.0, 2.5]
    grid_exit = [0.3, 0.5]
    grid_lookback = [40, 60, 90]
    grid_max_hl = [20, 30]

    instruments = default_instruments()
    markets = default_markets()

    # Cria UM feed compartilhado entre runs.
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus) if args.mock \
        else RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()
    cache = IntradayCache()

    combos = list(itertools.product(grid_entry, grid_exit, grid_lookback,
                                      grid_max_hl))
    print(f"Grid search: {len(combos)} combinações")
    rows = []
    for i, (es, xs, lb, mhl) in enumerate(combos, start=1):
        if xs >= es:
            continue   # exit precisa ser < entry
        strat = MeanReversionPairsStrategy(
            ticker_a=args.ticker_a, ticker_b=args.ticker_b,
            beta=25.0, beta_window=120, beta_min_samples=30,
            lookback_bars=lb, min_samples=20,
            entry_sigma=es, exit_sigma=xs,
            max_half_life_bars=mhl,
        )
        bt = Backtester(feed, instruments, [strat],
                        cache=cache, markets=markets)
        result = bt.run([args.ticker_a, args.ticker_b],
                        start=start_dt, end=end_dt,
                        config=BacktestConfig(starting_aum=args.starting_aum))
        rep = build_report(result, instruments)
        ts = rep.overall_trades
        rs = rep.overall_returns
        pf = (ts.profit_factor if ts.profit_factor != float("inf")
              else float("nan"))
        row = {
            "entry_sigma": es, "exit_sigma": xs,
            "lookback_bars": lb, "max_hl_bars": mhl,
            "n_trades": ts.n_trades,
            "win_rate": ts.win_rate,
            "profit_factor": pf,
            "expectancy": ts.expectancy,
            "sharpe": rs.sharpe_annual,
            "sortino": rs.sortino_annual,
            "max_dd": rs.max_drawdown,
            "total_pnl": rs.total_pnl,
        }
        rows.append(row)
        print(f"  [{i:3d}/{len(combos)}] es={es} xs={xs} lb={lb} mhl={mhl} → "
              f"sharpe={rs.sharpe_annual:+.2f}  pnl={rs.total_pnl:+,.0f}")

    feed.stop()

    df = pd.DataFrame(rows).sort_values("sharpe", ascending=False)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "grid.csv", index=False)
    print(f"\n--- Top 10 por Sharpe ---")
    cols = ["entry_sigma", "exit_sigma", "lookback_bars", "max_hl_bars",
            "n_trades", "win_rate", "profit_factor", "sharpe", "total_pnl"]
    print(df[cols].head(10).to_string(index=False))
    print(f"\nGrid completo salvo em {out}/grid.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
