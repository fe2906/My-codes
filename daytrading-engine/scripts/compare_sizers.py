"""Roda o mesmo backtest com dois sizers e imprime comparativo.

Default: FixedContractSizer(1) vs KellyFractionalSizer(0.5).

Uso:
    python scripts/compare_sizers.py --start 2026-02-03 --end 2026-05-02
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics.report import build_report                                # noqa: E402
from backtest import Backtester, BacktestConfig                          # noqa: E402
from backtest.kelly_sizer import KellyFractionalSizer                    # noqa: E402
from backtest.sizer import FixedContractSizer, PositionSizer             # noqa: E402
from config.instruments import default_instruments                       # noqa: E402
from config.markets import default_markets                               # noqa: E402
from data.ingestion.bus import MarketDataBus                             # noqa: E402
from data.ingestion.cache import IntradayCache                           # noqa: E402
from data.ingestion.feed import MockBloombergFeed                        # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed              # noqa: E402
from strategies.loader import load_strategies                            # noqa: E402


def _run(sizer: PositionSizer, label: str, args, instruments, markets,
         start_dt: datetime, end_dt: datetime) -> None:
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus) if args.mock \
        else RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()
    cache = IntradayCache()

    strategies = load_strategies()
    bt = Backtester(feed, instruments, strategies,
                    sizer=sizer, cache=cache, markets=markets)
    result = bt.run(args.tickers, start=start_dt, end=end_dt,
                    config=BacktestConfig(starting_aum=args.starting_aum))
    feed.stop()

    rep = build_report(result, instruments)
    rs = rep.overall_returns
    ts = rep.overall_trades

    print(f"\n=== {label} ===")
    print(f"  trades:           {ts.n_trades}")
    print(f"  win rate:         {ts.win_rate:.2%}")
    print(f"  profit factor:    "
          f"{ts.profit_factor if ts.profit_factor != float('inf') else float('inf'):.3f}")
    print(f"  expectancy:       R$ {ts.expectancy:+,.2f}")
    print(f"  sharpe (anual):   {rs.sharpe_annual:+.3f}")
    print(f"  sortino (anual):  {rs.sortino_annual:+.3f}")
    print(f"  max drawdown:     R$ {rs.max_drawdown:+,.2f} ({rs.max_drawdown_pct:+.2%})")
    print(f"  P&L total (net):  R$ {rs.total_pnl:+,.2f}")
    print(f"  ending equity:    R$ {rs.final_equity:,.2f}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--tickers", nargs="+",
                        default=["WDOA Curncy", "XBA Index"])
    parser.add_argument("--starting-aum", type=float, default=100_000.0)
    parser.add_argument("--mock", action="store_true",
                        help="Mock feed; cache deve estar populado.")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8194)
    parser.add_argument("--kelly-fraction", type=float, default=0.5)
    parser.add_argument("--max-fraction", type=float, default=0.25)
    parser.add_argument("--max-contracts", type=int, default=10)
    parser.add_argument("--warmup-trades", type=int, default=20)
    parser.add_argument("--window-trades", type=int, default=60)
    parser.add_argument("--nocional-aprox", type=float, default=51_200.0,
                        help="Nocional médio por contrato em BRL "
                             "(WDO ~5120 × R$10/pt = R$51.200; usar como proxy).")
    args = parser.parse_args(argv)

    instruments = default_instruments()
    markets = default_markets()
    start_dt = datetime.combine(date.fromisoformat(args.start), time.min,
                                 tzinfo=timezone.utc)
    end_dt = datetime.combine(date.fromisoformat(args.end), time.min,
                              tzinfo=timezone.utc)

    print(f"Comparativo de sizers")
    print(f"  range:    {args.start} → {args.end}")
    print(f"  tickers:  {args.tickers}")
    print(f"  AUM:      R$ {args.starting_aum:,.2f}")

    fixed = FixedContractSizer(contracts=1)
    _run(fixed, "FixedContractSizer(1)", args, instruments, markets,
         start_dt, end_dt)

    kelly = KellyFractionalSizer(
        aum_brl=args.starting_aum,
        nocional_por_contrato=args.nocional_aprox,
        kelly_fraction=args.kelly_fraction,
        max_fraction=args.max_fraction,
        max_contracts=args.max_contracts,
        min_contracts=1,
        window_trades=args.window_trades,
        warmup_trades=args.warmup_trades,
    )
    _run(kelly, f"KellyFractionalSizer(kf={args.kelly_fraction}, "
                f"cap={args.max_fraction*100:.0f}%, max={args.max_contracts})",
         args, instruments, markets, start_dt, end_dt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
