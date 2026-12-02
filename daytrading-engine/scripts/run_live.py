"""LIVE runner — Bloomberg ao vivo + estratégias + EMSXExecutor.

Pré-requisito: `TRADING_ENV=LIVE`. O `config.environment.get_environment()`
exige a frase `ATIVAR LIVE` no startup (única cerimônia de ativação).

Defaults conservadores (mesmos do EMSXExecutor):
- Sandbox `//blp/emsx.uat`
- `dry_run=True` (monta request mas NÃO envia)
- Para enviar de fato: `--no-dry-run`. Para PROD: `--service //blp/emsx.prod`.

Uso típico (sandbox):
    TRADING_ENV=LIVE python scripts/run_live.py
Uso real (UAT enviando):
    TRADING_ENV=LIVE python scripts/run_live.py --no-dry-run
Uso PROD:
    TRADING_ENV=LIVE python scripts/run_live.py --no-dry-run --service //blp/emsx.prod
"""
from __future__ import annotations

import argparse
import signal
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from account.fills_store import FillsStore                            # noqa: E402
from backtest.pnl import PnlTracker                                    # noqa: E402
from backtest.sizer import FixedContractSizer                          # noqa: E402
from config.environment import (                                       # noqa: E402
    ExecutionEnvironment, get_environment,
)
from config.instruments import default_instruments                     # noqa: E402
from config.markets import default_markets                             # noqa: E402
from data.ingestion.aggregator import BarAggregator                   # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed           # noqa: E402
from data.ingestion.bus import MarketDataBus                          # noqa: E402
from data.ingestion.types import Bar                                  # noqa: E402
from execution.dispatch import dispatch_signal                        # noqa: E402
from execution.router import OrderRouter                              # noqa: E402
from features.regime.hmm import HMMRegimeDetector                     # noqa: E402
from features.tda.change_point import TDARegimeDetector               # noqa: E402
from meta.pipeline import MetaPipeline                                # noqa: E402
from risk.flatten_scheduler import FlattenScheduler                   # noqa: E402
from risk.limits_loader import load_risk_limits                       # noqa: E402
from risk.overlay import RiskOverlay                                  # noqa: E402
from strategies.base import normalize_signals                         # noqa: E402
from strategies.loader import load_strategies                         # noqa: E402


def _print_banner(service: str, dry_run: bool, require_arm: bool) -> None:
    bar = "=" * 70
    print("\n" + bar)
    print("   DAYTRADE ENGINE — LIVE RUNNER")
    print(f"   service:        {service}")
    print(f"   dry_run:        {dry_run}  (true = monta request mas NÃO envia)")
    print(f"   require_arm:    {require_arm}  (true = consulta arm_file)")
    print(bar + "\n")


def _make_dispatcher(router, sizer, flatten_sched, overlay, pnl_tracker,
                     meta_filter):
    def dispatch(strategies, bar: Bar, bus=None) -> None:
        ts = bar.ts_open.strftime("%H:%M:%S")
        for strat in strategies:
            for sig in normalize_signals(strat.on_bar(bar)):
                print(f"[{ts}] SIG  {sig.strategy_id:30s} {sig.signal.value:5s}")
                if sig.target_ticker == bar.ticker or bus is None:
                    target_price = bar.close
                else:
                    last_bar = bus.latest_bar(sig.target_ticker)
                    target_price = last_bar.close if last_bar else bar.close
                result = dispatch_signal(
                    sig, bar_close=bar.close, bar_ts=bar.ts_open,
                    router=router, sizer=sizer,
                    flatten_sched=flatten_sched, overlay=overlay,
                    meta_filter=meta_filter,
                    target_price=target_price,
                )
                if result.blocked:
                    print(f"[{ts}] BLOCK [{result.block_reason}] {result.block_detail}")
                    continue
                if result.fill is None:
                    continue
                fill = result.fill
                realized_gross, fee = pnl_tracker.on_fill(fill)
                overlay.update_fill(fill, realized_pnl=realized_gross - fee)
                print(f"[{ts}] FILL {fill.order_id} {fill.side.value} "
                      f"{fill.quantity} {fill.ticker} @ {fill.price} "
                      f"pos->{router.position(sig.target_ticker)} "
                      f"pnl_gross={realized_gross:+.2f} fee={fee:.2f}")
    return dispatch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", default="//blp/emsx.uat",
                        help="EMSX service path (default sandbox UAT)")
    parser.add_argument("--broker", default="BB", help="EMSX broker code")
    parser.add_argument("--dry-run", action="store_true", default=True,
                        help="Monta requests mas NÃO envia (default).")
    parser.add_argument("--no-dry-run", dest="dry_run", action="store_false",
                        help="ENVIA ordens reais via EMSX.")
    parser.add_argument("--require-arm", action="store_true",
                        help="Exige arm_file ativo (use o dashboard para armar).")
    parser.add_argument("--bar-seconds", type=int, default=60)
    parser.add_argument("--contracts", type=int, default=1)
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8194)
    parser.add_argument("--hmm-states", type=int, default=2)
    parser.add_argument("--hmm-warmup", type=int, default=100)
    parser.add_argument("--meta-model-dir", default=None)
    args = parser.parse_args(argv)

    # Resolve env. Como get_environment() exige TTY + frase, a chamada cai
    # em PAPER se o terminal não permitir LIVE; nesse caso, abortamos.
    env = get_environment()
    if env is not ExecutionEnvironment.LIVE:
        print(f"ERRO: env resolvido = {env.value}; este script exige LIVE.",
              file=sys.stderr)
        print("Sete TRADING_ENV=LIVE e rode em terminal interativo.",
              file=sys.stderr)
        return 2

    _print_banner(args.service, args.dry_run, args.require_arm)

    # Construção
    bus = MarketDataBus()
    feed = RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()

    instruments = default_instruments()
    markets = default_markets()

    hmm = HMMRegimeDetector(n_states=args.hmm_states,
                            warmup_bars=args.hmm_warmup)
    tda = TDARegimeDetector(window_size=80, warmup_returns=80)
    bus.on_bar(hmm.update)
    bus.on_bar(tda.update)

    strategies = load_strategies(regime_detector=hmm, tda_detector=tda)
    if not strategies:
        print("Nenhuma estratégia enabled em strategies.yaml.", file=sys.stderr)
        feed.stop()
        return 1
    for s in strategies:
        s.bind(bus)

    aggregator = BarAggregator(bus, interval_seconds=args.bar_seconds)

    # Router LIVE com EMSX kwargs.
    router = OrderRouter(
        env,
        live_executor_kwargs={
            "service": args.service,
            "broker": args.broker,
            "dry_run": args.dry_run,
            "require_arm_file": args.require_arm,
        },
    )
    # Inicia a Session do EMSX se sair do dry-run.
    if hasattr(router.executor, "start"):
        router.executor.start()
    sizer = FixedContractSizer(contracts=args.contracts)

    # ARM check: se require-arm e arm-file inativo, oferece armar agora
    # via prompt. Se usuário recusar, abortamos antes de subscribe.
    if args.require_arm and not args.dry_run:
        from execution.emsx import read_arm_state, write_arm_state
        state = read_arm_state()
        if not state.armed:
            print("ATENÇÃO: --require-arm setado mas arm-file está inativo.")
            ans = input("Armar LIVE agora? [y/N]: ").strip().lower()
            if ans != "y":
                print("Recusado. Encerrando sem subscribe.", file=sys.stderr)
                feed.stop()
                if hasattr(router.executor, "stop"):
                    router.executor.stop()
                return 3
            write_arm_state(True)
            print("LIVE armado.")

    fills_store = FillsStore()
    print(f"FillsStore: {fills_store.count()} fills no histórico (DB local)")

    def _on_flatten_fill(fill) -> None:
        ts = fill.timestamp.strftime("%H:%M:%S")
        print(f"[{ts}] FLAT {fill.order_id} EOD flatten {fill.ticker}")

    flatten_sched = FlattenScheduler(
        router=router, instruments=instruments, markets=markets, bus=bus,
        minutes_before_close=10, on_fill=_on_flatten_fill,
    )

    risk_limits = load_risk_limits()
    overlay = RiskOverlay(
        limits=risk_limits, instruments=instruments,
        get_position=lambda t: router.position(t),
    )

    pnl_tracker = PnlTracker(
        point_values={t: spec.point_value for t, spec in instruments.items()}
    )

    meta_filter: MetaPipeline | None = None
    if args.meta_model_dir:
        meta_filter = MetaPipeline.load(Path(args.meta_model_dir))
        print(f"MetaPipeline carregado de {args.meta_model_dir}")

    bus.on_bar(overlay.update_bar)
    dispatch = _make_dispatcher(router, sizer, flatten_sched, overlay,
                                pnl_tracker, meta_filter)
    bus.on_bar(lambda bar: dispatch(strategies, bar, bus=bus))

    tickers = sorted({getattr(s, "target_ticker", None) for s in strategies
                      if hasattr(s, "target_ticker")} - {None})
    print(f"Estratégias: {len(strategies)}, tickers: {tickers}")
    feed.subscribe(tickers)
    flatten_sched.start()
    print(f"FlattenScheduler: {len(flatten_sched._threads)} mercado(s) armado(s)\n")  # noqa: SLF001

    print("Streaming LIVE... Ctrl+C para parar.\n")
    stop = {"v": False}

    def _on_sigint(*_a):
        stop["v"] = True

    signal.signal(signal.SIGINT, _on_sigint)
    try:
        while not stop["v"]:
            time.sleep(0.5)
    finally:
        flatten_sched.stop()
        aggregator.flush()
        feed.stop()
        if hasattr(router.executor, "stop"):
            router.executor.stop()
        print(f"\nshutdown — posições: {router.executor.current_positions()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
