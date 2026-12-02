"""Paper-trading runner — Bloomberg ao vivo + estratégias do strategies.yaml.

** GARANTIAS DE SEGURANÇA (não tocam EMSX) **
- Ambiente forçado a PAPER explicitamente, não via env var.
- Hard assert de que executor é PaperExecutor (TypeError em runtime se não for).
- Hard assert de que `execution.emsx` não foi importado em momento algum.
- Banner vermelho VISÍVEL no startup confirmando o ambiente.
- Se qualquer guard falhar, processo aborta antes do primeiro tick.

Fluxo:
    Bloomberg → MarketDataBus
                    ├─ TopOfBook → estratégia (atualiza OBI)
                    ├─ Tick      → estratégia (atualiza VPIN)
                    │            → BarAggregator (acumula bar)
                    └─ Bar       → estratégia.on_bar (decide signal)
                                 → dispatcher → PaperExecutor

Ctrl+C para encerrar limpo (flush dos bars em construção, stop do feed).

TODO da próxima rodada: timer wall-clock que dispara flatten ~10 min antes
do close de cada mercado (já temos `flatten_time_utc` no calendário).
"""
from __future__ import annotations

import argparse
import signal
import sys
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Console exibe horários em Brasília (UTC-3). Brasil aboliu DST em 2019,
# então é offset fixo. Storage interno permanece em UTC.
BR_TZ = timezone(timedelta(hours=-3))


def _br_hms(dt: datetime) -> str:
    """Datetime UTC → string HH:MM:SS em horário de Brasília."""
    return dt.astimezone(BR_TZ).strftime("%H:%M:%S")

# Console Windows usa cp1252 por default e quebra em chars UTF-8 como `→`.
# Reconfigura stdout/stderr para UTF-8 antes de qualquer print.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# fmt: off
# ---------- HARD GUARDS DE SEGURANÇA — NÃO MOVER ----------
# Trava 1: emsx não pode estar importado quando começamos. Se algum import
# acima vazasse para emsx, esse assert falha aqui antes de qualquer dano.
assert "execution.emsx" not in sys.modules, "BLOQUEIO: execution.emsx está importado"

from config.environment import ExecutionEnvironment              # noqa: E402
from execution.base import Order, OrderSide, OrderType           # noqa: E402
from execution.paper import PaperExecutor                        # noqa: E402
from execution.router import OrderRouter                         # noqa: E402

# Trava 2: ambiente PAPER explícito — NUNCA derivado de env var ou função.
PAPER_ENV: ExecutionEnvironment = ExecutionEnvironment.PAPER
# fmt: on

from account.command_bus import CommandBus                      # noqa: E402
from account.fills_store import FillsStore                      # noqa: E402
from account.runtime_state import RuntimeStateWriter            # noqa: E402
from account.strategy_toggle import StrategyToggle              # noqa: E402
from backtest.pnl import PnlTracker                             # noqa: E402
from backtest.sizer import (                                     # noqa: E402
    FixedContractSizer,
    PositionSizer,
    VolTargetSignalMultSizer,
)
from config.instruments import default_instruments              # noqa: E402
from config.markets import default_markets                      # noqa: E402
from data.ingestion.aggregator import BarAggregator             # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed     # noqa: E402
from data.ingestion.bus import MarketDataBus                    # noqa: E402
from data.ingestion.feed import BloombergFeed, MockBloombergFeed  # noqa: E402
from data.ingestion.types import Bar, Tick, TickType, TopOfBook  # noqa: E402
from execution.dispatch import dispatch_signal                  # noqa: E402
from execution.fees import FeeModel, fee_model_from_config      # noqa: E402
from features.regime.hmm import HMMRegimeDetector               # noqa: E402
from features.tda.change_point import TDARegimeDetector         # noqa: E402
from meta.pipeline import MetaPipeline                          # noqa: E402
from risk.flatten_scheduler import FlattenScheduler             # noqa: E402
from risk.limits_loader import load_risk_limits                 # noqa: E402
from risk.overlay import RiskOverlay                            # noqa: E402
from strategies.base import SignalType, normalize_signals       # noqa: E402
from strategies.loader import load_strategies                   # noqa: E402


def _print_banner(env: ExecutionEnvironment, mock: bool) -> None:
    bar = "=" * 70
    print("\n" + bar)
    print(f"   DAYTRADE ENGINE PAPER RUNNER")
    print(f"   Ambiente:   {env.value.upper()}    (NUNCA envia ordens ao EMSX)")
    print(f"   Feed:       {'MOCK (sem terminal)' if mock else 'REAL Bloomberg'}")
    print(bar + "\n")


def _verify_paper_safety(router: OrderRouter) -> None:
    """Hard guards que matam o processo se algo do EMSX vazar."""
    if router.env is not ExecutionEnvironment.PAPER:
        raise RuntimeError(f"BLOQUEIO: router.env = {router.env}, esperado PAPER")
    if not isinstance(router.executor, PaperExecutor):
        raise RuntimeError(
            f"BLOQUEIO: router.executor é {type(router.executor).__name__}, "
            f"esperado PaperExecutor"
        )
    if "execution.emsx" in sys.modules:
        raise RuntimeError("BLOQUEIO: execution.emsx foi importado — abortando")


def _attach_console_loggers(bus: MarketDataBus) -> None:
    def on_book(tob: TopOfBook) -> None:
        ts = _br_hms(tob.ts)
        bid = f"{tob.bid:.4f}" if tob.bid is not None else "-"
        ask = f"{tob.ask:.4f}" if tob.ask is not None else "-"
        bs = tob.bid_size if tob.bid_size is not None else 0
        as_ = tob.ask_size if tob.ask_size is not None else 0
        print(f"[{ts}] BOOK {tob.ticker:14s} bid={bid}x{bs:<4d} ask={ask}x{as_:<4d}")

    def on_bar(bar: Bar) -> None:
        ts = _br_hms(bar.ts_open)
        print(f"[{ts}] BAR  {bar.ticker:14s} O={bar.open:.4f} "
              f"H={bar.high:.4f} L={bar.low:.4f} C={bar.close:.4f} "
              f"V={bar.volume} n={bar.num_events}")

    bus.on_top_of_book(on_book)
    bus.on_bar(on_bar)


def _make_dispatcher(
    router: OrderRouter,
    sizer: PositionSizer,
    instruments,
    flatten_sched: FlattenScheduler,
    overlay: RiskOverlay,
    pnl_tracker: PnlTracker,
    fee_models: dict[str, FeeModel],
    fills_store: "FillsStore",
    paper_run_id: str,
    strategy_toggle: "StrategyToggle",
    *,
    meta_filter: MetaPipeline | None = None,
    slippage_pts: dict[str, float] | None = None,
):
    """Dispatcher: signal → meta-filter → travas → executor → fee → P&L tracker."""

    def dispatch(strategies, bar: Bar, bus=None) -> None:
        ts = _br_hms(bar.ts_open)
        disabled = strategy_toggle.get_disabled()
        for strat in strategies:
            # Sempre chama on_bar para manter lookback fresco; descarta
            # signals se a strategy está desabilitada via dashboard.
            emitted = normalize_signals(strat.on_bar(bar))
            if strat.id in disabled:
                continue
            for sig in emitted:
                print(f"[{ts}] SIG  {sig.strategy_id:30s} {sig.signal.value:5s} "
                      f"conf={sig.confidence:.2f} feat={sig.features_triggered}")
                # Pairs strategy emite p/ outro ticker → preço do bar trigger
                # estaria errado. Buscamos o preço do ticker certo no bus.
                if sig.target_ticker == bar.ticker or bus is None:
                    target_price = bar.close
                else:
                    last_bar = bus.latest_bar(sig.target_ticker)
                    target_price = last_bar.close if last_bar else bar.close
                result = dispatch_signal(
                    sig,
                    bar_close=bar.close,
                    bar_ts=bar.ts_open,
                    router=router, sizer=sizer,
                    flatten_sched=flatten_sched, overlay=overlay,
                    meta_filter=meta_filter,
                    target_price=target_price,
                    slippage_pts=slippage_pts,
                )
                if result.blocked:
                    print(f"[{ts}] BLOCK [{result.block_reason}] {result.block_detail}")
                    continue
                if result.fill is None:
                    continue
                fill = result.fill
                # Aplica fee model do instrumento (fill no PaperExecutor sai
                # com fees=0; calculamos aqui pra alimentar P&L net e overlay).
                spec = instruments[fill.ticker]
                fee_model = fee_models[fill.ticker]
                fee_brl = fee_model.compute_fee(
                    qty=fill.quantity, price=fill.price,
                    point_value=spec.point_value,
                )
                fill = replace(fill, fees=fee_brl, paper_run_id=paper_run_id)
                # Persiste fill com fees no DB (substitui o on_fill antigo
                # do executor, que não tinha fee/run_id).
                fills_store.record(fill)
                # Atualiza P&L tracker; passa realized líquido para o overlay
                # (drawdown reflete impacto real na conta).
                realized_gross, fee = pnl_tracker.on_fill(fill)
                overlay.update_fill(fill, realized_pnl=realized_gross - fee)
                print(f"[{ts}] FILL {fill.order_id} {fill.side.value} "
                      f"{fill.quantity} {fill.ticker} @ {fill.price} "
                      f"pos->{router.position(sig.target_ticker)} "
                      f"pnl_gross={realized_gross:+.2f} fee={fee:.2f}")
                if overlay.is_kill_switched and overlay.kill_reason is not None:
                    print(f"[{ts}] KILL SWITCH ARMED: {overlay.kill_reason.code} "
                          f"— {overlay.kill_reason.detail}")

    return dispatch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true",
                        help="Usa MockBloombergFeed (sem terminal). Útil para teste.")
    parser.add_argument("--bar-seconds", type=int, default=60,
                        help="Intervalo do BarAggregator. Default 60s.")
    parser.add_argument("--contracts", type=int, default=None,
                        help="Se setado, força FixedContractSizer com N "
                             "contratos. Default: usa VolTargetSignalMultSizer "
                             "(método D — vol-target × signal-multiplier).")
    parser.add_argument("--margin-pct-per-trade", type=float, default=0.15,
                        help="Fração do AUM em margem por entrada base "
                             "(antes do multiplicador). Default 0.15 = 15%%.")
    parser.add_argument("--mult-max", type=float, default=2.0,
                        help="Cap do signal-multiplier sobre o tamanho base. "
                             "Default 2.0 (entrada base 1× a 2× em signal forte).")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8194)
    parser.add_argument("--hmm-states", type=int, default=2,
                        help="Nº de estados do HMMRegimeDetector. Default 2.")
    parser.add_argument("--hmm-warmup", type=int, default=100,
                        help="Bars antes do HMM começar a inferir. Default 100.")
    parser.add_argument("--tda-window", type=int, default=80,
                        help="Janela do TDARegimeDetector em retornos.")
    parser.add_argument("--tda-warmup", type=int, default=80,
                        help="Bars antes do TDA começar a reportar.")
    parser.add_argument("--meta-model-dir", default=None,
                        help="Diretório com MetaPipeline salvo (filtra signals "
                             "via meta-modelo). Sem isto, dispatcher passa direto.")
    parser.add_argument("--no-warmup", action="store_true",
                        help="Pula o warmup histórico do dia atual. Sem isto, "
                             "ao iniciar o paper puxa bars (e opcionalmente "
                             "ticks) desde o open do mercado para já chegar "
                             "com features quentes (ORB com range, mean rev "
                             "com lookback cheio).")
    parser.add_argument("--warmup-ticks", action="store_true",
                        help="Inclui ticks (TRADE+BID+ASK) no warmup, além de "
                             "bars 1min. Aquece OBI/VPIN. Custoso: o fetch "
                             "intraday de ticks pode demorar minutos quando "
                             "a sessão está em curso; default é OFF.")
    args = parser.parse_args(argv)

    _print_banner(PAPER_ENV, mock=args.mock)

    # --- Componentes ---
    bus = MarketDataBus()
    feed: BloombergFeed
    if args.mock:
        feed = MockBloombergFeed(bus)
    else:
        feed = RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()

    instruments = default_instruments()
    markets = default_markets()

    # HMM e TDA Regime Detectors são caros e podem disparar exceções
    # numéricas (covariância não positiva-definida em bars degenerados).
    # Só os instanciamos se alguma strategy do yaml precisar — checamos
    # peeking o yaml antes de criar.
    import yaml as _yaml          # noqa: PLC0415
    from strategies.loader import DEFAULT_PATH as _STRAT_YAML  # noqa: PLC0415
    _raw = _yaml.safe_load(_STRAT_YAML.read_text(encoding="utf-8")) or {}
    needs_hmm = needs_tda = False
    for _name, _params in _raw.items():
        if not isinstance(_params, dict) or not _params.get("enabled"):
            continue
        rf = _params.get("regime_filter") or {}
        if not rf.get("enabled"):
            continue
        if rf.get("hmm_mode"):
            needs_hmm = True
        if rf.get("tda_z_threshold") is not None:
            needs_tda = True

    hmm: HMMRegimeDetector | None = None
    tda: TDARegimeDetector | None = None
    if needs_hmm:
        hmm = HMMRegimeDetector(n_states=args.hmm_states,
                                 warmup_bars=args.hmm_warmup)
        bus.on_bar(hmm.update)
        print("RegimeDetector: HMM ativo (alguma strategy usa regime_filter)")
    if needs_tda:
        tda = TDARegimeDetector(window_size=args.tda_window,
                                 warmup_returns=args.tda_warmup)
        bus.on_bar(tda.update)
        print("RegimeDetector: TDA ativo")
    if not (needs_hmm or needs_tda):
        print("RegimeDetector: nenhuma strategy usa regime_filter — pulando HMM/TDA.")

    strategies = load_strategies(regime_detector=hmm, tda_detector=tda)
    if not strategies:
        print("Nenhuma estratégia enabled em strategies.yaml. Encerrando.")
        feed.stop()
        return 1

    # Bind cada estratégia no bus (recebe book + tick).
    for s in strategies:
        s.bind(bus)

    # Warmup histórico (default: ON quando real feed, idempotente).
    # Importante: roda ANTES de criar `aggregator` para que os ticks
    # publicados durante o replay não gerem bars sintéticos duplicados.
    # Roda ANTES de subscrever o dispatcher no bus para que signals
    # geradas no warmup não disparem ordens.
    if not args.mock and not args.no_warmup:
        _run_warmup(feed, bus, strategies, instruments, markets,
                    include_ticks=args.warmup_ticks)

    # BarAggregator gera bars sintéticos no bus a partir dos ticks.
    aggregator = BarAggregator(bus, interval_seconds=args.bar_seconds)

    # Router PAPER + verificação dura.
    router = OrderRouter(PAPER_ENV)
    _verify_paper_safety(router)

    # Risk overlay (Camada 5): limites duros aplicados a cada signal.
    # Carrega antes do sizer porque VolTargetSignalMultSizer usa o AUM.
    risk_limits = load_risk_limits()

    # Sizer: padrão é VolTarget × signal-multiplier; --contracts força fixed.
    sizer: PositionSizer
    if args.contracts is not None:
        sizer = FixedContractSizer(contracts=args.contracts)
        print(f"Sizer: FixedContractSizer({args.contracts})")
    else:
        sizer = VolTargetSignalMultSizer(
            aum_brl=risk_limits.aum_brl,
            instruments=instruments,
            bus=bus,
            margin_pct_per_trade=args.margin_pct_per_trade,
            mult_max=args.mult_max,
        )
        print(f"Sizer: VolTargetSignalMultSizer "
              f"(margin_pct={args.margin_pct_per_trade}, "
              f"mult_max={args.mult_max}, AUM=R$ {risk_limits.aum_brl:,.0f})")

    # Persiste fills em SQLite (mesma DB do AccountStore). Em caso de erro
    # de persistência o fill em memória não é prejudicado (callback isolado).
    # Cada paper-run recebe um UUID — o extractor de trades usa isso para
    # não cruzar fills entre runs (evita trades fantasma quando um run é
    # abortado sem flatten).
    paper_run_id = str(uuid.uuid4())
    fills_store = FillsStore(paper_run_id=paper_run_id)
    runtime_writer = RuntimeStateWriter(paper_run_id=paper_run_id)
    cmd_bus = CommandBus()
    strategy_toggle = StrategyToggle()
    # Persistência ocorre no dispatcher (depois que o fee model é aplicado),
    # não pelo on_fill do executor — assim o DB grava fills com fees != 0.
    print(f"Paper run id: {paper_run_id}")
    print(f"FillsStore: {fills_store.count()} fills no histórico (DB local)")

    # Fee model por instrumento — também usado pelo flatten EOD callback.
    # (Construção definitiva acontece mais adiante; aqui só guardamos refs
    # para o callback poder consultar quando o flatten dispara.)
    _fee_models_holder: dict[str, FeeModel] = {}

    # Flatten scheduler: programa flatten-at-EOD por mercado e bloqueia
    # reabertura após disparo.
    def _on_flatten_fill(fill) -> None:
        # Aplica fee + persiste com run_id (idem dispatcher).
        spec = instruments[fill.ticker]
        if fill.ticker in _fee_models_holder:
            fee = _fee_models_holder[fill.ticker].compute_fee(
                qty=fill.quantity, price=fill.price,
                point_value=spec.point_value,
            )
            fill = replace(fill, fees=fee, paper_run_id=paper_run_id)
            fills_store.record(fill)
        ts = _br_hms(fill.timestamp)
        print(f"[{ts}] FLAT {fill.order_id} {fill.side.value} "
              f"{fill.quantity} {fill.ticker} @ {fill.price} "
              f"fee={fill.fees:.2f} (EOD flatten)")

    flatten_sched = FlattenScheduler(
        router=router, instruments=instruments, markets=markets, bus=bus,
        minutes_before_close=10, on_fill=_on_flatten_fill,
    )
    overlay = RiskOverlay(
        limits=risk_limits, instruments=instruments,
        get_position=lambda t: router.position(t),
    )
    print(f"RiskOverlay armado:")
    print(f"  max_drawdown_daily_pct = {risk_limits.max_drawdown_daily_pct}")
    print(f"  max_position_per_asset = {risk_limits.max_position_per_asset}")
    print(f"  max_consecutive_losing_trades = {risk_limits.max_consecutive_losing_trades}")
    print(f"  vol_breaker = (window={risk_limits.vol_circuit_breaker_window_min}, "
          f"mult={risk_limits.vol_circuit_breaker_multiplier})")

    # P&L tracker para alimentar o overlay com realized P&L.
    pnl_tracker = PnlTracker(
        point_values={t: spec.point_value for t, spec in instruments.items()}
    )

    # Meta-modelo (opcional): carrega pipeline salvo de um diretório.
    meta_filter: MetaPipeline | None = None
    if args.meta_model_dir:
        meta_filter = MetaPipeline.load(Path(args.meta_model_dir))
        print(f"MetaPipeline carregado de {args.meta_model_dir}: "
              f"threshold={meta_filter.threshold}, "
              f"features={meta_filter.extractor.feature_names}")

    # Bus alimenta o vol breaker do overlay com cada bar.
    bus.on_bar(overlay.update_bar)

    # Fee model por instrumento (override do spec ganha do default do mercado;
    # ausência de ambos cai em ZeroFeeModel — mesma resolução do backtester).
    fee_models: dict[str, FeeModel] = _fee_models_holder
    for ticker, spec in instruments.items():
        cfg = spec.fee_model_config or markets[spec.market].default_fee_model_config
        fee_models[ticker] = fee_model_from_config(cfg)

    # Slippage (mesma fonte do backtest: config/backtest.yaml).
    # Aplica 1 tick (BUY +slip; SELL -slip) — paper reflete custo de
    # execução realista alinhado ao backtest.
    paper_slippage_pts: dict[str, float] = {}
    _bt_yaml = Path(__file__).resolve().parents[1] / "config" / "backtest.yaml"
    if _bt_yaml.exists():
        try:
            import yaml as _yaml  # noqa: PLC0415
            _bt_cfg = _yaml.safe_load(_bt_yaml.read_text(encoding="utf-8")) or {}
            paper_slippage_pts = {str(k): float(v)
                                    for k, v in (_bt_cfg.get("slippage") or {}).items()}
        except Exception as exc:
            print(f"[slippage] erro lendo backtest.yaml: {exc!r}")
    if paper_slippage_pts:
        print(f"Slippage paper: {paper_slippage_pts}")

    # Dispatcher: bar → estratégia → travas → executor → fee → tracker.
    dispatch = _make_dispatcher(router, sizer, instruments,
                                flatten_sched, overlay, pnl_tracker,
                                fee_models, fills_store, paper_run_id,
                                strategy_toggle,
                                meta_filter=meta_filter,
                                slippage_pts=paper_slippage_pts)
    bus.on_bar(lambda bar: dispatch(strategies, bar, bus=bus))

    # Runtime state writer + command bus poll: a cada bar, o paper publica
    # snapshot pra dashboard ler ao vivo, e processa comandos pendentes
    # (force flatten, reset). Não polla com mais frequência que bars pra
    # manter o paper IO-bound em ticks/bars, não em filesystem.
    def _on_bar_runtime(bar: Bar) -> None:
        from datetime import date as _date  # noqa: PLC0415
        from analytics.trade import extract_open_legs  # noqa: PLC0415
        try:
            today = bar.ts_open.date()
            positions = router.executor.current_positions()
            last_prices: dict[str, float] = {}
            for t in instruments:
                lb = bus.latest_bar(t)
                if lb is not None:
                    last_prices[t] = float(lb.close)
            realized_today = pnl_tracker.realized_by_day.get(today, 0.0)
            fees_today = pnl_tracker.fees_by_day.get(today, 0.0)
            # Legs abertas (FIFO) deste run + unrealized P&L.
            run_fills = fills_store.query()
            run_fills = [f for f in run_fills if f.paper_run_id == paper_run_id]
            point_values = {tk: spec.point_value
                              for tk, spec in instruments.items()}
            open_legs = extract_open_legs(run_fills, point_values, last_prices)
            unrealized = sum(float(leg["unrealized_pnl"]) for leg in open_legs)
            feed_down = (
                feed.is_connection_down
                if isinstance(feed, RealBloombergFeed) else False
            )
            reconnects = (
                feed.reconnect_count
                if isinstance(feed, RealBloombergFeed) else 0
            )
            runtime_writer.update(
                feed_down=feed_down,
                reconnect_count=reconnects,
                positions=positions,
                last_prices=last_prices,
                realized_today_gross=realized_today,
                realized_today_fees=fees_today,
                kill_switch_armed=overlay.is_kill_switched,
                kill_reason=(overlay.kill_reason.code
                              if overlay.kill_reason else None),
                n_fills_today=fills_store.count(),
                strategy_ids=[s.id for s in strategies],
                disabled_strategies=sorted(strategy_toggle.get_disabled()),
                open_legs=open_legs,
                unrealized_pnl=unrealized,
            )
        except Exception as exc:
            print(f"[runtime_writer] erro: {exc!r}")

        # Processa comandos pendentes do dashboard.
        for cmd in cmd_bus.poll():
            ts_str = _br_hms(bar.ts_open)
            try:
                if cmd.name == "flatten_all":
                    print(f"[{ts_str}] CMD flatten_all (id={cmd.cmd_id})")
                    n_fills = 0
                    for market_code in markets:
                        fills = flatten_sched.flatten_market(market_code,
                                                              bar.ts_open)
                        n_fills += len(fills)
                    cmd_bus.mark_done(cmd, {"status": "ok",
                                             "fills": n_fills})
                elif cmd.name == "unblock_markets":
                    print(f"[{ts_str}] CMD unblock_markets (id={cmd.cmd_id})")
                    # Reverte um Force Flatten anterior — paper volta a
                    # aceitar entradas. NÃO mexe em posições atuais.
                    before = sorted(flatten_sched._blocked_markets)  # noqa: SLF001
                    flatten_sched._blocked_markets.clear()           # noqa: SLF001
                    cmd_bus.mark_done(cmd, {"status": "ok",
                                             "unblocked": before})
                elif cmd.name == "reset_positions":
                    print(f"[{ts_str}] CMD reset_positions (id={cmd.cmd_id})")
                    if isinstance(router.executor, PaperExecutor):
                        # Acesso direto: PaperExecutor não tem API pública pra
                        # zerar posições, e este comando só é seguro quando
                        # já estão em zero. Loga estado antes.
                        before = dict(router.executor._positions)  # noqa: SLF001
                        router.executor._positions.clear()         # noqa: SLF001
                        cmd_bus.mark_done(cmd, {"status": "ok",
                                                 "before": before})
                    else:
                        cmd_bus.mark_done(cmd, {"status": "skipped",
                                                 "reason": "not paper"})
                else:
                    cmd_bus.mark_done(cmd, {"status": "unknown"})
            except Exception as exc:
                cmd_bus.mark_done(cmd, {"status": "error",
                                         "error": repr(exc)})

    bus.on_bar(_on_bar_runtime)

    # Console loggers.
    _attach_console_loggers(bus)

    # Tickers únicos pelo conjunto de estratégias instanciadas.
    tickers = sorted({s.target_ticker for s in strategies if hasattr(s, "target_ticker")})
    print(f"Estratégias: {len(strategies)}")
    for s in strategies:
        print(f"  - {s.id} ({getattr(s, 'target_ticker', '?')})")
    print(f"Tickers: {tickers}\n")

    feed.subscribe(tickers)

    # Re-verify após tudo configurado e ANTES do primeiro tick.
    _verify_paper_safety(router)

    # Programa flatten-at-EOD para os mercados ativos hoje.
    flatten_sched.start()
    n_armed = sum(1 for _ in flatten_sched._threads)  # noqa: SLF001
    print(f"FlattenScheduler: {n_armed} mercado(s) armado(s) para flatten "
          f"(10 min antes do close)\n")

    if args.mock:
        # Modo demo: emite ticks/books fake para validar o pipeline.
        _drive_mock(feed, bus, tickers, seconds=10)
        aggregator.flush()
        flatten_sched.stop()
        feed.stop()
        return 0

    print("Streaming ao vivo... Ctrl+C para parar.\n")
    stop = {"v": False}

    def _on_sigint(*_a) -> None:
        stop["v"] = True

    signal.signal(signal.SIGINT, _on_sigint)
    try:
        while not stop["v"]:
            time.sleep(0.5)
    finally:
        flatten_sched.stop()
        aggregator.flush()
        feed.stop()
        # Re-verify depois do shutdown também — paranoia explícita.
        _verify_paper_safety(router)
        print("\n--- shutdown ---")
        print(f"Posições remanescentes: {router.executor.current_positions()}")
        print(f"Total fills (memória):  {len(router.executor.get_fills())}")
        print(f"Total fills (DB):       {fills_store.count()}")
        if isinstance(feed, RealBloombergFeed):
            print(f"Reconnects observados:  {feed.reconnect_count}")
    return 0


def _run_warmup(
    feed: BloombergFeed,
    bus: MarketDataBus,
    strategies,
    instruments,
    markets,
    *,
    include_ticks: bool = False,
) -> None:
    """Pré-aquece features das estratégias com dados históricos do dia atual.

    Para cada ticker das strategies, puxa bars 1min da abertura do mercado
    até agora e replaya cronologicamente no bus, chamando `strategy.on_bar()`
    direto para encher lookback (mean rev, ORB) — o dispatcher ainda não
    está registrado neste ponto, então signals geradas são descartadas.

    Se `include_ticks=True` e houver strategy de book/tick, também puxa
    ticks BID/ASK/TRADE para acordar OBI/VPIN; isso é caro durante sessão
    em curso e fica off por padrão (OBI/VPIN warmup naturalmente quando o
    paper começa a streamar ao vivo).
    """
    from backtest.book_reconstructor import TopOfBookReconstructor   # noqa: PLC0415
    from config.markets import session_window_utc                    # noqa: PLC0415
    from data.ingestion.cache import IntradayCache                   # noqa: PLC0415
    from data.ingestion.historical import HistoricalLoader           # noqa: PLC0415
    from data.ingestion.tick_cache import IntradayTickCache          # noqa: PLC0415
    from data.ingestion.tick_historical import TickHistoricalLoader  # noqa: PLC0415
    from data.ingestion.types import TickType                        # noqa: PLC0415
    from strategies.ob_imbalance import OrderBookImbalanceStrategy   # noqa: PLC0415

    tickers = sorted({s.target_ticker for s in strategies
                      if hasattr(s, "target_ticker")})
    need_ticks = include_ticks and any(
        isinstance(s, OrderBookImbalanceStrategy) for s in strategies
    )

    now_utc = datetime.now(timezone.utc)
    today = now_utc.date()

    bars_loader = HistoricalLoader(feed, cache=IntradayCache())
    ticks_loader = TickHistoricalLoader(feed, cache=IntradayTickCache()) \
        if need_ticks else None

    print(f"\n--- WARMUP histórico (today={today}, ticks={'on' if need_ticks else 'off'}) ---")
    bars_all: list = []
    ticks_all: list = []
    for ticker in tickers:
        spec = instruments[ticker]
        market = markets[spec.market]
        win = session_window_utc(market, today)
        if win is None:
            print(f"  {ticker}: sem pregão hoje — skip")
            continue
        s_open, s_close = win
        if now_utc <= s_open:
            print(f"  {ticker}: mercado abre {s_open.strftime('%H:%M')} UTC — skip")
            continue
        end = min(now_utc, s_close)
        bars = bars_loader.load_range(ticker, s_open, end, interval_minutes=1)
        bars_all.extend(bars)
        print(f"  {ticker}: {len(bars):>5} bars de 1min ({s_open.strftime('%H:%M')}"
              f"→{end.strftime('%H:%M')} UTC)")
        if ticks_loader is not None:
            ticks = ticks_loader.load_range(ticker, s_open, end)
            ticks_all.extend(ticks)
            print(f"  {ticker}: {len(ticks):>5} ticks (TRADE+BID+ASK)")

    bars_all.sort(key=lambda b: (b.ts_open, b.ticker))
    ticks_all.sort(key=lambda t: (t.ts, t.ticker))

    book_recon = TopOfBookReconstructor(bus) if need_ticks else None
    bi = ti = 0
    while bi < len(bars_all) or ti < len(ticks_all):
        next_bar_ts = bars_all[bi].ts_open if bi < len(bars_all) else None
        next_tick_ts = ticks_all[ti].ts if ti < len(ticks_all) else None
        if next_tick_ts is None or (next_bar_ts is not None
                                     and next_bar_ts <= next_tick_ts):
            bar = bars_all[bi]
            bus.publish_bar(bar)
            for s in strategies:
                s.on_bar(bar)   # alimenta lookback; signal é descartado
            bi += 1
        else:
            tick = ticks_all[ti]
            if tick.tick_type is TickType.TRADE:
                bus.publish_tick(tick)
            elif book_recon is not None:
                book_recon.on_tick(tick)
            ti += 1
    print(f"--- WARMUP completo: {len(bars_all)} bars, {len(ticks_all)} ticks ---\n")


def _drive_mock(
    feed: MockBloombergFeed,
    bus: MarketDataBus,
    tickers: list[str],
    *,
    seconds: int = 10,
) -> None:
    """Modo demo do --mock: book com bias LONG forte para disparar a
    estratégia. Bid=100 / Ask=10 → OBI ≈ +0.82, bem acima do threshold."""
    import random
    rng = random.Random(42)
    base = {t: 5_120.0 if "WDO" in t or "Curncy" in t else 130_000.0 for t in tickers}
    end = time.time() + seconds
    while time.time() < end:
        t = rng.choice(tickers)
        ts = datetime.now(timezone.utc)
        mid = base[t] + rng.uniform(-0.5, 0.5)
        feed.push_top_of_book(TopOfBook(
            ticker=t, ts=ts,
            bid=round(mid - 0.25, 4), bid_size=100,
            ask=round(mid + 0.25, 4), ask_size=10,
        ))
        feed.push_tick(Tick(
            ticker=t, ts=ts, tick_type=TickType.TRADE,
            price=round(mid, 4), size=rng.randint(1, 10),
        ))
        time.sleep(0.05)


if __name__ == "__main__":
    sys.exit(main())
