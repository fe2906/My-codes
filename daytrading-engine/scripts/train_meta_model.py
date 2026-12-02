"""Treina o meta-modelo (López de Prado) a partir de backtest histórico.

Pipeline:
1. Carrega bars históricos do cache local (DuckDB) — fetch via Bloomberg
   se necessário (mock feed se `--mock`).
2. Roda o `Backtester` sobre o range, coletando todos os signals emitidos.
3. Aplica `TripleBarrierLabeler` (TP/SL/timeout) sobre os signals.
4. Extrai features via `MetaFeatureExtractor`.
5. Treina `XGBoostMetaModel` no dataset balanceado (binarizado).
6. Salva `MetaPipeline` em `--out` (JSON XGBoost + meta.json).

Uso:
    python scripts/train_meta_model.py \\
        --start 2026-04-01 --end 2026-04-30 \\
        --tickers "WDOA Curncy" "XBA Index" \\
        --out models/meta_pipeline_v1

Em pregão fechado, use `--mock` com seed historical via outro script
(útil só pra dry-run; treino sério precisa do terminal).
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

import numpy as np

# Reconfigura stdout para UTF-8 antes de qualquer print (Windows console).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backtest import Backtester, BacktestConfig                     # noqa: E402
from config.instruments import default_instruments                   # noqa: E402
from config.markets import default_markets                           # noqa: E402
from data.ingestion.bloomberg_feed import RealBloombergFeed          # noqa: E402
from data.ingestion.bus import MarketDataBus                         # noqa: E402
from data.ingestion.cache import IntradayCache                       # noqa: E402
from data.ingestion.feed import MockBloombergFeed                    # noqa: E402
from data.ingestion.historical import HistoricalLoader               # noqa: E402
from meta.dataset import build_training_dataset                      # noqa: E402
from meta.feature_extractor import MetaFeatureExtractor              # noqa: E402
from meta.model import XGBoostMetaModel                              # noqa: E402
from meta.pipeline import MetaPipeline                               # noqa: E402
from meta.triple_barrier import TripleBarrierLabeler                 # noqa: E402
from strategies.loader import load_strategies                        # noqa: E402


DEFAULT_FEATURE_KEYS = ["obi", "vpin", "z", "half_life", "beta"]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", required=True, help="Data inicial YYYY-MM-DD")
    p.add_argument("--end", required=True, help="Data final YYYY-MM-DD (exclusiva)")
    p.add_argument("--tickers", nargs="+", default=None,
                   help="Tickers a backtestar. Default: todos do instruments.yaml.")
    p.add_argument("--feature-keys", nargs="*", default=DEFAULT_FEATURE_KEYS,
                   help="Chaves do dict signal.features_triggered a extrair.")
    p.add_argument("--tp-pct", type=float, default=0.005,
                   help="Profit-take em fração do preço (0.005 = 0.5%%).")
    p.add_argument("--sl-pct", type=float, default=0.005,
                   help="Stop-loss em fração do preço.")
    p.add_argument("--vertical-bars", type=int, default=30,
                   help="Vertical timeout em bars.")
    p.add_argument("--threshold", type=float, default=0.5,
                   help="Threshold no MetaPipeline final.")
    p.add_argument("--out", required=True,
                   help="Diretório onde salvar o pipeline treinado.")
    p.add_argument("--mock", action="store_true",
                   help="Usa MockBloombergFeed (treino requer cache pré-populado).")
    p.add_argument("--starting-aum", type=float, default=100_000.0)
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=8194)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    start_date = date.fromisoformat(args.start)
    end_date = date.fromisoformat(args.end)
    start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(end_date, time.min, tzinfo=timezone.utc)
    if start_dt >= end_dt:
        print("ERRO: --start deve ser antes de --end", file=sys.stderr)
        return 2

    instruments = default_instruments()
    markets = default_markets()
    tickers = args.tickers or list(instruments.keys())
    print(f"Treino meta-modelo")
    print(f"  range:    {args.start} → {args.end}")
    print(f"  tickers:  {tickers}")
    print(f"  TP/SL:    ±{args.tp_pct*100:.2f}%  vertical={args.vertical_bars} bars")
    print(f"  features: {args.feature_keys}")
    print(f"  out:      {args.out}\n")

    # Feed + cache
    bus = MarketDataBus()
    if args.mock:
        feed = MockBloombergFeed(bus)
    else:
        feed = RealBloombergFeed(bus, host=args.host, port=args.port)
    feed.start()

    cache = IntradayCache()
    # Pre-fetch via HistoricalLoader (popula cache se vazio).
    loader = HistoricalLoader(feed, cache=cache)
    for t in tickers:
        loader.load_range(t, start_dt, end_dt, interval_minutes=1)

    # Backtest. NÃO passa regime_detector — para o treino do meta-modelo
    # queremos TODOS os signals (incluindo os que o filtro bloquearia).
    strategies = load_strategies()
    bt = Backtester(feed, instruments, strategies, cache=cache, markets=markets)
    result = bt.run(
        tickers, start=start_dt, end=end_dt,
        config=BacktestConfig(starting_aum=args.starting_aum),
    )
    feed.stop()

    print(f"\nBacktest:")
    print(f"  bars: range completo carregado em cache")
    print(f"  signals emitidos: {len(result.emitted_signals)}")
    print(f"  fills:            {result.num_fills}")

    if not result.emitted_signals:
        print("ERRO: nenhum signal emitido — sem dataset para treinar.",
              file=sys.stderr)
        return 1

    # Constrói bars_by_ticker do cache para o labeler.
    bars_by_ticker = {
        t: cache.get_bars(t, start_dt, end_dt, interval_minutes=1)
        for t in tickers
    }

    # Labeling + dataset
    extractor = MetaFeatureExtractor(feature_keys=args.feature_keys)
    labeler = TripleBarrierLabeler(
        tp_pct=args.tp_pct, sl_pct=args.sl_pct,
        vertical_bars=args.vertical_bars,
    )
    ds = build_training_dataset(
        result.emitted_signals, bars_by_ticker, extractor, labeler,
    )
    print(f"\nDataset:")
    print(f"  X shape: {ds.X.shape}")
    print(f"  y shape: {ds.y.shape}")
    if len(ds.y) > 0:
        unique, counts = np.unique(ds.y, return_counts=True)
        print(f"  classes: {dict(zip(unique.tolist(), counts.tolist()))}")

    if len(ds.y) < 20:
        print(f"AVISO: poucos exemplos rotulados ({len(ds.y)}) — "
              "modelo pouco confiável.", file=sys.stderr)
    if len(np.unique(ds.y)) < 2:
        print("ERRO: dataset com apenas uma classe — não dá para treinar.",
              file=sys.stderr)
        return 1

    # Treino + save
    model = XGBoostMetaModel()
    model.fit(ds.X, ds.y)
    pipeline = MetaPipeline(
        model=model, extractor=extractor, threshold=float(args.threshold),
    )
    out_dir = Path(args.out)
    pipeline.save(out_dir)
    print(f"\nPipeline salvo em {out_dir}")
    fi = model.feature_importances_
    if fi is not None:
        print("Feature importances:")
        for name, imp in zip(extractor.feature_names, fi):
            print(f"  {name:24s} {imp:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
