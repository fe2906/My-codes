"""Smoke test contra o terminal Bloomberg real.

Roda cinco verificações em sequência, imprimindo output detalhado para
revisão. Existe especificamente para validar a Fase 1.5 antes de empilhar
estratégias (Fase 2) em cima — descobrir formato de ticker errado, quota
estourada, ou bug em INDX_MWEIGHT_HIST aqui é muito mais barato.

Uso típico (com terminal Bloomberg ativo na máquina):
    python scripts/validate_blpapi.py
    python scripts/validate_blpapi.py --subscribe-seconds 30
    python scripts/validate_blpapi.py --asof 2026-04-30
    python scripts/validate_blpapi.py --skip-subscribe

A ordem importa: members PRIMEIRO (sem event loop ativo), depois history,
depois subscribe (que liga o event loop até o stop).
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.markets import default_markets, previous_trading_day  # noqa: E402
from data.ingestion.bus import MarketDataBus  # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed  # noqa: E402
from data.ingestion.types import Tick, TopOfBook  # noqa: E402

DEFAULT_TICKERS = ["WDOA Curncy", "XBA Index"]
DEFAULT_INDICES = ["IBX Index", "NDX Index"]


def _hr(label: str) -> None:
    print("\n" + "=" * 70)
    print(f"  {label}")
    print("=" * 70)


def _resolve_asof(asof_str: str | None) -> date:
    if asof_str:
        return date.fromisoformat(asof_str)
    today = date.today()
    # Se hoje não é dia útil B3, recua para o último útil — evita pedir
    # composição de um feriado e ter resultado vazio sem motivo claro.
    b3 = default_markets()["B3"]
    prev = previous_trading_day(b3, today + timedelta(days=1))
    return prev or today


def _validate_connection(feed: RealBloombergFeed) -> None:
    _hr("1. Conectando ao terminal Bloomberg")
    feed.start()
    print("  Session.start() OK")
    print(f"  host={feed._host}:{feed._port}")  # noqa: SLF001


def _validate_index_members(
    feed: RealBloombergFeed,
    indices: list[str],
    asof: date,
) -> dict[str, int]:
    _hr(f"2. Composição de índices em {asof.isoformat()}")
    counts: dict[str, int] = {}
    for idx in indices:
        try:
            members = feed.index_members_on(idx, asof)
        except Exception as e:
            print(f"  {idx:12s} ERRO: {type(e).__name__}: {e}")
            counts[idx] = -1
            continue
        counts[idx] = len(members)
        print(f"\n  {idx} — {len(members)} membros")
        for i, m in enumerate(members[:5]):
            print(f"    {i+1:2d}. {m.ticker:30s} weight={m.weight_pct:7.4f}%")
        if len(members) > 5:
            print(f"    ... +{len(members) - 5} membros")
        if members:
            sample = members[0].ticker
            print(f"  formato do ticker (sample): {sample!r}")
            tokens = sample.split()
            print(f"  tokens: {tokens}")
    return counts


def _validate_history(
    feed: RealBloombergFeed,
    tickers: list[str],
    asof: date,
) -> dict[str, int]:
    _hr(f"3. Historical intraday bars (1min) em {asof.isoformat()}")
    # Janela de 1h centrada no meio do pregão B3 da data: 14:00 BRT (17:00 UTC).
    end = datetime.combine(asof, datetime.min.time(), tzinfo=timezone.utc) \
        + timedelta(hours=18)
    start = end - timedelta(hours=1)
    print(f"  janela: {start.isoformat()} -> {end.isoformat()}")

    counts: dict[str, int] = {}
    for t in tickers:
        try:
            bars = feed.historical_intraday_bars(t, start, end, interval_minutes=1)
        except Exception as e:
            print(f"  {t:14s} ERRO: {type(e).__name__}: {e}")
            counts[t] = -1
            continue
        counts[t] = len(bars)
        print(f"\n  {t}: {len(bars)} barras")
        if bars:
            print(f"    primeira: {bars[0].ts_open}  O/H/L/C={bars[0].open}/{bars[0].high}/{bars[0].low}/{bars[0].close}  vol={bars[0].volume}")
            print(f"    última:   {bars[-1].ts_open}  close={bars[-1].close}")
    return counts


def _validate_subscribe(
    feed: RealBloombergFeed,
    bus: MarketDataBus,
    tickers: list[str],
    seconds: int,
) -> tuple[int, int]:
    _hr(f"4. Subscribe persistente ({seconds}s)")
    tick_n = [0]
    book_n = [0]
    sample_tick = [None]
    sample_book = [None]

    def on_tick(t: Tick) -> None:
        tick_n[0] += 1
        if sample_tick[0] is None:
            sample_tick[0] = t

    def on_book(b: TopOfBook) -> None:
        book_n[0] += 1
        if sample_book[0] is None:
            sample_book[0] = b

    bus.on_tick(on_tick)
    bus.on_top_of_book(on_book)

    feed.subscribe(tickers)
    print(f"  active_tickers: {sorted(feed.active_tickers())}")
    print(f"  aguardando {seconds}s...")
    deadline = time.time() + seconds
    last_print = 0.0
    while time.time() < deadline:
        time.sleep(0.5)
        elapsed = seconds - max(0, deadline - time.time())
        if elapsed - last_print >= 5:
            print(f"    [{int(elapsed):>3d}s] ticks={tick_n[0]} books={book_n[0]}")
            last_print = elapsed

    print(f"\n  TOTAL: ticks={tick_n[0]} books={book_n[0]}")
    if sample_tick[0] is not None:
        t = sample_tick[0]
        print(f"  sample tick: {t.ticker} {t.tick_type.value} px={t.price} sz={t.size} ts={t.ts}")
    if sample_book[0] is not None:
        b = sample_book[0]
        print(f"  sample book: {b.ticker} bid={b.bid}x{b.bid_size} ask={b.ask}x{b.ask_size}")

    if tick_n[0] == 0 and book_n[0] == 0:
        print("  ATENÇÃO: zero updates. Mercado pode estar fechado ou tickers errados.")
    return tick_n[0], book_n[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asof", default=None,
                        help="Data para members/history (YYYY-MM-DD). Default: último dia útil B3.")
    parser.add_argument("--tickers", nargs="*", default=DEFAULT_TICKERS,
                        help="Tickers para subscribe e history.")
    parser.add_argument("--indices", nargs="*", default=DEFAULT_INDICES,
                        help="Índices para INDX_MWEIGHT_HIST.")
    parser.add_argument("--subscribe-seconds", type=int, default=15)
    parser.add_argument("--skip-members", action="store_true")
    parser.add_argument("--skip-history", action="store_true")
    parser.add_argument("--skip-subscribe", action="store_true")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8194)
    args = parser.parse_args(argv)

    asof = _resolve_asof(args.asof)
    print(f"asof = {asof.isoformat()} ({asof.strftime('%A')})")
    print(f"tickers = {args.tickers}")
    print(f"indices = {args.indices}")

    bus = MarketDataBus()
    feed = RealBloombergFeed(bus, host=args.host, port=args.port)
    summary = {"connection": False, "members": {}, "history": {}, "subscribe": (0, 0)}
    try:
        _validate_connection(feed)
        summary["connection"] = True

        if not args.skip_members:
            summary["members"] = _validate_index_members(feed, args.indices, asof)

        if not args.skip_history:
            summary["history"] = _validate_history(feed, args.tickers, asof)

        if not args.skip_subscribe:
            summary["subscribe"] = _validate_subscribe(
                feed, bus, args.tickers, args.subscribe_seconds,
            )
    finally:
        feed.stop()

    _hr("RESUMO")
    print(f"  conexão:    {'OK' if summary['connection'] else 'FALHOU'}")
    if summary["members"]:
        for idx, n in summary["members"].items():
            status = "OK" if n > 0 else ("VAZIO" if n == 0 else "ERRO")
            print(f"  members {idx:12s}: {n:>4d} membros  [{status}]")
    if summary["history"]:
        for t, n in summary["history"].items():
            status = "OK" if n > 0 else ("VAZIO" if n == 0 else "ERRO")
            print(f"  history {t:14s}: {n:>4d} barras   [{status}]")
    if not args.skip_subscribe:
        ticks, books = summary["subscribe"]
        print(f"  subscribe: ticks={ticks} books={books}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
