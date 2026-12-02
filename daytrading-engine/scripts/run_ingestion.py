"""Bootstrap da Camada 1: abre subscriptions persistentes e fica streaming.

Modos:
    python scripts/run_ingestion.py                 # BLPAPI real (terminal ativo)
    python scripts/run_ingestion.py --mock          # mock feed (gera ticks falsos)
    python scripts/run_ingestion.py --tickers "PETR4 BS Equity" "VALE3 BS Equity"

Tickers default vêm de config/instruments.yaml.
"""
from __future__ import annotations

import argparse
import random
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data.ingestion import MarketDataBus, MockBloombergFeed  # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed  # noqa: E402
from data.ingestion.types import Tick, TickType, TopOfBook  # noqa: E402


def _load_default_tickers() -> list[str]:
    cfg = Path(__file__).resolve().parents[1] / "config" / "instruments.yaml"
    with cfg.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return [v["bbg_ticker"] for v in data.values()
            if isinstance(v, dict) and "bbg_ticker" in v]


def _attach_console_loggers(bus: MarketDataBus) -> None:
    def on_tick(t: Tick) -> None:
        ts = t.ts.strftime("%H:%M:%S.%f")[:-3]
        print(f"[{ts}] TICK {t.ticker:12s} {t.tick_type.value:5s} "
              f"px={t.price:>10.4f} sz={t.size:>4d}")

    def on_book(tob: TopOfBook) -> None:
        ts = tob.ts.strftime("%H:%M:%S.%f")[:-3]
        bid = f"{tob.bid:.4f}" if tob.bid is not None else "  --  "
        ask = f"{tob.ask:.4f}" if tob.ask is not None else "  --  "
        bs = tob.bid_size if tob.bid_size is not None else 0
        as_ = tob.ask_size if tob.ask_size is not None else 0
        print(f"[{ts}] BOOK {tob.ticker:12s} bid={bid} x{bs:<4d} | ask={ask} x{as_:<4d}")

    bus.on_tick(on_tick)
    bus.on_top_of_book(on_book)


def _drive_mock(feed: MockBloombergFeed, tickers: list[str], n_events: int = 20) -> None:
    rng = random.Random(42)
    base = {t: 100.0 + i * 50.0 for i, t in enumerate(tickers)}
    for _ in range(n_events):
        t = rng.choice(tickers)
        ts = datetime.now(timezone.utc)
        mid = base[t] + rng.uniform(-0.5, 0.5)
        spread = 0.05 if "Index" in t else 0.5
        feed.push_top_of_book(TopOfBook(
            ticker=t, ts=ts,
            bid=round(mid - spread / 2, 4), bid_size=rng.randint(1, 50),
            ask=round(mid + spread / 2, 4), ask_size=rng.randint(1, 50),
        ))
        feed.push_tick(Tick(
            ticker=t, ts=ts, tick_type=TickType.TRADE,
            price=round(mid, 4), size=rng.randint(1, 10),
        ))
        time.sleep(0.1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="Usa MockBloombergFeed.")
    parser.add_argument("--tickers", nargs="*", default=None,
                        help="Sobrescreve tickers do instruments.yaml.")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8194)
    parser.add_argument("--mock-events", type=int, default=20,
                        help="Nº de ticks falsos (modo --mock).")
    args = parser.parse_args(argv)

    tickers = args.tickers or _load_default_tickers()
    if not tickers:
        print("ERRO: nenhum ticker definido (instruments.yaml vazio?).", file=sys.stderr)
        return 2

    bus = MarketDataBus()
    _attach_console_loggers(bus)

    if args.mock:
        feed: MockBloombergFeed | RealBloombergFeed = MockBloombergFeed(bus)
    else:
        feed = RealBloombergFeed(bus, host=args.host, port=args.port)

    print(f"Mode={'MOCK' if args.mock else 'REAL'}  tickers={tickers}")
    feed.start()
    feed.subscribe(tickers)
    print(f"Subscriptions ativas: {sorted(feed.active_tickers())}\n")

    if args.mock:
        _drive_mock(feed, tickers, n_events=args.mock_events)
        feed.stop()
        return 0

    print("Streaming... Ctrl+C para parar.\n")
    stop_flag = {"v": False}

    def _on_sigint(*_a) -> None:
        stop_flag["v"] = True

    signal.signal(signal.SIGINT, _on_sigint)
    try:
        while not stop_flag["v"]:
            time.sleep(0.5)
    finally:
        feed.stop()
        if isinstance(feed, RealBloombergFeed):
            print(f"\nshutdown — reconnects observados: {feed.reconnect_count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
