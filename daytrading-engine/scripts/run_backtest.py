"""Roda backtest histórico, computa métricas e salva relatório.

Saídas (em --out):
- `result.pkl`   — `BacktestResult` serializado (carregável depois para análise).
- `report.txt`   — resumo em texto (mesma string mostrada no console).
- `trades.csv`   — todos os trades fechados.
- `daily.csv`    — P&L diário (gross e net).

O backtest usa as estratégias enabled em `strategies.yaml`. Para rodar
sem terminal Bloomberg, use `--mock` (apenas dry-run; cache real precisa
ter sido pré-populado via `run_paper.py` ou outro fetch).
"""
from __future__ import annotations

import argparse
import pickle
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics.report import build_report, render_text_summary             # noqa: E402
from backtest import Backtester, BacktestConfig                            # noqa: E402
from backtest.sizer import (                                               # noqa: E402
    FixedContractSizer,
    PositionSizer,
    VolTargetSignalMultSizer,
)
from config.instruments import default_instruments                         # noqa: E402
from config.markets import default_markets                                 # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed                # noqa: E402
from data.ingestion.bus import MarketDataBus                               # noqa: E402
from data.ingestion.cache import IntradayCache                             # noqa: E402
from data.ingestion.feed import MockBloombergFeed                          # noqa: E402
from data.ingestion.historical import HistoricalLoader                     # noqa: E402
from risk.limits_loader import load_risk_limits                            # noqa: E402
from strategies.loader import load_strategies                              # noqa: E402


_DEFAULT_BACKTEST_YAML = (
    Path(__file__).resolve().parents[1] / "config" / "backtest.yaml"
)


def _load_yaml_defaults() -> dict:
    """Lê config/backtest.yaml se existir. Vira dict de defaults pro argparse;
    flags de CLI fazem override. Sem yaml → dict vazio (CLI exige args)."""
    if not _DEFAULT_BACKTEST_YAML.exists():
        return {}
    try:
        import yaml  # noqa: PLC0415
        with _DEFAULT_BACKTEST_YAML.open(encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except Exception as exc:
        print(f"[backtest.yaml] erro lendo defaults: {exc!r}", file=sys.stderr)
        return {}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    d = _load_yaml_defaults()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", default=d.get("start"),
                   help="YYYY-MM-DD (default: config/backtest.yaml)")
    p.add_argument("--end", default=d.get("end"),
                   help="YYYY-MM-DD exclusivo (default: config/backtest.yaml)")
    p.add_argument("--tickers", nargs="+", default=d.get("tickers"))
    p.add_argument("--starting-aum", type=float,
                   default=float(d.get("starting_aum", 100_000.0)))
    p.add_argument("--out", default=d.get("out"),
                   help="Diretório de saída (default: config/backtest.yaml)")
    p.add_argument("--mock", action="store_true",
                   default=bool(d.get("mock", False)),
                   help="Mock feed; cache deve ter dados.")
    p.add_argument("--meta-model-dir", default=d.get("meta_model_dir"),
                   help="Diretório do MetaPipeline salvo (filtra signals).")
    p.add_argument("--with-ticks", action="store_true",
                   default=bool(d.get("with_ticks", False)),
                   help="Puxa tick histórico (consome quota Bloomberg).")
    p.add_argument("--contracts", type=int,
                   default=d.get("contracts"),
                   help="Se setado, força FixedContractSizer com N contratos. "
                        "Default: VolTargetSignalMultSizer (mesmo do paper).")
    p.add_argument("--margin-pct-per-trade", type=float,
                   default=float(d.get("margin_pct_per_trade", 0.15)))
    p.add_argument("--mult-max", type=float,
                   default=float(d.get("mult_max", 2.0)))
    p.add_argument("--host", default=d.get("host", "localhost"))
    p.add_argument("--port", type=int, default=int(d.get("port", 8194)))
    args = p.parse_args(argv)
    if not args.start or not args.end:
        p.error("--start e --end são obrigatórios "
                "(via CLI ou config/backtest.yaml)")
    # `out` ausente → auto-nome com timestamp local. Mantém runs únicos
    # e ordenáveis na seleção do dashboard.
    if not args.out:
        args.out = f"backtests/bt_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}"
    return args


def _to_date(v) -> date:
    """Aceita str ISO ou date object (yaml.safe_load parsea data nativamente)."""
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    start_dt = datetime.combine(_to_date(args.start), time.min,
                                 tzinfo=timezone.utc)
    end_dt = datetime.combine(_to_date(args.end), time.min,
                              tzinfo=timezone.utc)
    # Clamp anti-flutuação: nunca incluir o dia atual (cache pode estar sendo
    # populado pelo paper rodando concorrente). Garante reprodutibilidade
    # bit a bit entre runs sucessivos.
    today_utc = datetime.combine(date.today(), time.min, tzinfo=timezone.utc)
    if end_dt > today_utc:
        print(f"  [aviso] end {end_dt.date()} > hoje — clampando para "
              f"{today_utc.date()} (exclusivo) pra evitar cache instável")
        end_dt = today_utc
    if start_dt >= end_dt:
        print("ERRO: --start deve ser antes de --end (após clamp do today)",
              file=sys.stderr)
        return 2

    instruments = default_instruments()
    markets = default_markets()
    tickers = args.tickers or list(instruments.keys())
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Backtest {args.start} → {args.end}")
    print(f"  tickers: {tickers}")
    print(f"  out:     {out_dir}\n")

    # Feed
    bus = MarketDataBus()
    feed = MockBloombergFeed(bus) if args.mock else \
        RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()

    # Cache + pre-fetch
    cache = IntradayCache()
    loader = HistoricalLoader(feed, cache=cache)
    for t in tickers:
        loader.load_range(t, start_dt, end_dt, interval_minutes=1)

    # Meta-filter opcional
    meta_filter = None
    if args.meta_model_dir:
        from meta.pipeline import MetaPipeline
        meta_filter = MetaPipeline.load(Path(args.meta_model_dir))
        print(f"  meta-filter: threshold={meta_filter.threshold}, "
              f"features={meta_filter.extractor.feature_names}")

    # Tick loader opcional (para OBI/VPIN em backtest)
    tick_loader = None
    if args.with_ticks:
        from data.ingestion.tick_cache import IntradayTickCache
        from data.ingestion.tick_historical import TickHistoricalLoader
        tcache = IntradayTickCache()
        tick_loader = TickHistoricalLoader(feed, cache=tcache)
        # Pre-fetch (popula cache se vazio).
        for t in tickers:
            n = len(tick_loader.load_range(t, start_dt, end_dt))
            print(f"  tick cache {t}: {n} ticks")

    # Sizer (default: VolTarget × signal-multiplier — alinha com o paper).
    sizer: PositionSizer
    if args.contracts is not None:
        sizer = FixedContractSizer(contracts=args.contracts)
        print(f"  sizer:    FixedContractSizer({args.contracts})")
    else:
        risk_limits = load_risk_limits()
        sizer = VolTargetSignalMultSizer(
            aum_brl=risk_limits.aum_brl,
            instruments=instruments,
            bus=bus,
            margin_pct_per_trade=args.margin_pct_per_trade,
            mult_max=args.mult_max,
        )
        print(f"  sizer:    VolTargetSignalMultSizer "
              f"(margin_pct={args.margin_pct_per_trade}, "
              f"mult_max={args.mult_max}, AUM=R$ {risk_limits.aum_brl:,.0f})")

    # Slippage (lê do yaml de backtest, não do CLI por simplicidade).
    slippage_pts: dict[str, float] = {}
    if _DEFAULT_BACKTEST_YAML.exists():
        try:
            import yaml as _yaml  # noqa: PLC0415
            _cfg = _yaml.safe_load(
                _DEFAULT_BACKTEST_YAML.read_text(encoding="utf-8")
            ) or {}
            slippage_pts = {str(k): float(v)
                              for k, v in (_cfg.get("slippage") or {}).items()}
        except Exception:
            pass
    if slippage_pts:
        print(f"  slippage: {slippage_pts}")

    # Backtest
    strategies = load_strategies()
    bt = Backtester(feed, instruments, strategies, sizer=sizer,
                    cache=cache, markets=markets, meta_filter=meta_filter,
                    tick_loader=tick_loader,
                    slippage_pts=slippage_pts)
    result = bt.run(tickers, start=start_dt, end=end_dt,
                    config=BacktestConfig(starting_aum=args.starting_aum))
    feed.stop()

    # Relatório
    report = build_report(result, instruments)
    summary = render_text_summary(report)
    print(summary)

    # Persiste
    (out_dir / "report.txt").write_text(summary, encoding="utf-8")
    with (out_dir / "result.pkl").open("wb") as fh:
        pickle.dump(result, fh)

    if report.trades:
        trades_df = pd.DataFrame([
            {
                "exit_ts": t.exit_ts.isoformat(),
                "entry_ts": t.entry_ts.isoformat(),
                "ticker": t.ticker, "side": t.side, "quantity": t.quantity,
                "entry_price": t.entry_price, "exit_price": t.exit_price,
                "pnl": t.pnl, "fees": t.fees, "pnl_net": t.pnl_net,
                "holding_seconds": t.holding_seconds,
                "strategy_id": t.strategy_id,
            }
            for t in report.trades
        ])
        trades_df.to_csv(out_dir / "trades.csv", index=False)

    if result.realized_by_day:
        daily_df = pd.DataFrame([
            {
                "day": d.isoformat(),
                "realized_gross": result.realized_by_day.get(d, 0.0),
                "fees": result.fees_by_day.get(d, 0.0),
                "realized_net": result.realized_by_day.get(d, 0.0)
                                 - result.fees_by_day.get(d, 0.0),
            }
            for d in sorted(set(result.realized_by_day) | set(result.fees_by_day))
        ])
        daily_df.to_csv(out_dir / "daily.csv", index=False)

    print(f"\nArquivos salvos em {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
