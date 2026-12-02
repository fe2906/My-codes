"""Smoke test: roda FibonacciRetracementStrategy isolada em cache local."""
from __future__ import annotations

import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics.report import build_report                     # noqa: E402
from backtest import Backtester, BacktestConfig               # noqa: E402
from backtest.sizer import FixedContractSizer                 # noqa: E402
from config.instruments import default_instruments            # noqa: E402
from config.markets import default_markets                    # noqa: E402
from data.ingestion.bus import MarketDataBus                  # noqa: E402
from data.ingestion.cache import IntradayCache                # noqa: E402
from data.ingestion.feed import MockBloombergFeed             # noqa: E402
from strategies.fibonacci import FibonacciRetracementStrategy # noqa: E402

start_dt = datetime.combine(date(2026, 4, 1), time.min, tzinfo=timezone.utc)
end_dt = datetime.combine(date(2026, 5, 3), time.min, tzinfo=timezone.utc)

inst = default_instruments()
mkt = default_markets()
for ticker in ("WDOA Curncy", "XBA Index"):
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus)
    feed.start()
    strat = FibonacciRetracementStrategy(ticker=ticker, swing_window=60)
    bt = Backtester(feed, inst, [strat], sizer=FixedContractSizer(1),
                    cache=IntradayCache(), markets=mkt)
    result = bt.run([ticker], start=start_dt, end=end_dt,
                    config=BacktestConfig(starting_aum=1_000_000))
    feed.stop()
    rep = build_report(result, inst)
    pnl = sum(t.pnl_net for t in rep.trades)
    print(f"{ticker}: n={rep.overall_trades.n_trades}  "
          f"pnl_net=R$ {pnl:+.2f}  "
          f"sharpe={rep.overall_returns.sharpe_annual:+.2f}  "
          f"PF={rep.overall_trades.profit_factor or 0:.2f}  "
          f"WR={rep.overall_trades.win_rate*100:.1f}%")
