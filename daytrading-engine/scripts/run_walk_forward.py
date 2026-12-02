"""Walk-forward analysis a partir do histórico cacheado.

Executa o backtester em janelas deslizantes (train + test), mostra
métricas por janela e o sumário agregado.

Uso:
    python scripts/run_walk_forward.py \\
        --start 2026-04-01 --end 2026-05-01 \\
        --tickers "WDOA Curncy" "XBA Index" \\
        --train-days 10 --test-days 2 --step-days 2 \\
        --out backtests/wf_2026-04
"""
from __future__ import annotations

import argparse
import pickle
import sys
from datetime import date
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics.walk_forward import (                                    # noqa: E402
    run_walk_forward, run_walk_forward_with_meta, summarize,
)
from config.instruments import default_instruments                       # noqa: E402
from config.markets import default_markets                               # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed              # noqa: E402
from data.ingestion.bus import MarketDataBus                             # noqa: E402
from data.ingestion.cache import IntradayCache                           # noqa: E402
from data.ingestion.feed import MockBloombergFeed                        # noqa: E402


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--tickers", nargs="+", default=None)
    p.add_argument("--train-days", type=int, default=10)
    p.add_argument("--test-days", type=int, default=2)
    p.add_argument("--step-days", type=int, default=None,
                   help="Default = test_days (sem overlap).")
    p.add_argument("--starting-aum", type=float, default=100_000.0)
    p.add_argument("--out", required=True)
    p.add_argument("--mock", action="store_true",
                   help="MockBloombergFeed (cache deve estar populado).")
    p.add_argument("--with-meta", action="store_true",
                   help="Retreina meta-modelo a cada janela (out-of-sample).")
    p.add_argument("--meta-tp-pct", type=float, default=0.003)
    p.add_argument("--meta-sl-pct", type=float, default=0.003)
    p.add_argument("--meta-vertical-bars", type=int, default=30)
    p.add_argument("--meta-threshold", type=float, default=0.55)
    p.add_argument("--meta-feature-keys", nargs="*",
                   default=["z", "half_life", "beta"])
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=8194)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    instruments = default_instruments()
    markets = default_markets()
    tickers = args.tickers or list(instruments.keys())
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Walk-forward {args.start} → {args.end}  "
          f"(train={args.train_days}d, test={args.test_days}d, "
          f"step={args.step_days or args.test_days}d)")
    print(f"  tickers: {tickers}")
    print(f"  out:     {out_dir}\n")

    bus = MarketDataBus()
    feed = MockBloombergFeed(bus) if args.mock \
        else RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()
    cache = IntradayCache()

    if args.with_meta:
        print(f"  modo: COM meta retreinado a cada janela "
              f"(thr={args.meta_threshold}, "
              f"tp={args.meta_tp_pct*100:.2f}%, sl={args.meta_sl_pct*100:.2f}%)")
        windows = run_walk_forward_with_meta(
            feed=feed, instruments=instruments, tickers=tickers,
            start=start, end=end,
            train_days=args.train_days, test_days=args.test_days,
            step_days=args.step_days,
            starting_aum=args.starting_aum,
            markets=markets, cache=cache,
            meta_feature_keys=args.meta_feature_keys,
            meta_tp_pct=args.meta_tp_pct,
            meta_sl_pct=args.meta_sl_pct,
            meta_vertical_bars=args.meta_vertical_bars,
            meta_threshold=args.meta_threshold,
        )
    else:
        windows = run_walk_forward(
            feed=feed, instruments=instruments, tickers=tickers,
            start=start, end=end,
            train_days=args.train_days, test_days=args.test_days,
            step_days=args.step_days,
            starting_aum=args.starting_aum,
            markets=markets, cache=cache,
        )
    feed.stop()

    if not windows:
        print("Nenhuma janela gerada — range pequeno demais?", file=sys.stderr)
        return 1

    rows = []
    for i, w in enumerate(windows):
        rs = w.report.overall_returns
        ts = w.report.overall_trades
        rows.append({
            "window": i,
            "train_start": w.train_start.isoformat(),
            "test_start": w.test_start.isoformat(),
            "test_end": w.test_end.isoformat(),
            "n_trades": ts.n_trades,
            "win_rate": ts.win_rate,
            "profit_factor": (ts.profit_factor
                              if ts.profit_factor != float("inf") else None),
            "expectancy": ts.expectancy,
            "sharpe_annual": rs.sharpe_annual,
            "sortino_annual": rs.sortino_annual,
            "max_drawdown": rs.max_drawdown,
            "total_pnl": rs.total_pnl,
        })
    df = pd.DataFrame(rows)
    print("\n--- Janelas ---")
    print(df.to_string(index=False))

    summary = summarize(windows)
    print("\n--- Summary ---")
    print(f"  n_windows:              {summary.n_windows}")
    print(f"  Sharpe (mean ± std):    {summary.sharpe_mean:+.3f} "
          f"± {summary.sharpe_std:.3f}")
    print(f"  Win rate médio:         {summary.win_rate_mean:.2%}")
    print(f"  P&L total (soma):       R$ {summary.pnl_total:+,.2f}")
    print(f"  Pior drawdown:          R$ {summary.drawdown_worst:+,.2f}")
    print(f"  Profit factor mediano:  {summary.profit_factor_median:.3f}")

    df.to_csv(out_dir / "windows.csv", index=False)
    with (out_dir / "windows.pkl").open("wb") as fh:
        pickle.dump(windows, fh)
    summary_dict = {
        "n_windows": summary.n_windows,
        "sharpe_mean": summary.sharpe_mean,
        "sharpe_std": summary.sharpe_std,
        "win_rate_mean": summary.win_rate_mean,
        "pnl_total": summary.pnl_total,
        "drawdown_worst": summary.drawdown_worst,
        "profit_factor_median": summary.profit_factor_median,
    }
    pd.Series(summary_dict).to_csv(out_dir / "summary.csv", header=False)
    print(f"\nArquivos salvos em {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
