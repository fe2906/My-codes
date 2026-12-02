"""Entrypoint: roda o scan e grava o relatório Top-N.

Uso:
    python -m polymarket_arb.cli --top 10 --out relatorio.md
    python -m polymarket_arb.cli --max-pages 5 --min-liquidity 20000

Read-only. Não envia ordens.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import datetime

from loguru import logger

from polymarket_arb.config import DEFAULT_SETTINGS, Settings
from polymarket_arb.engines.fair_value import NullBackend, ResearchBackend, scan_fair_value
from polymarket_arb.engines.structural import near_misses, required_token_ids, scan_structural
from polymarket_arb.ingestion import ClobClient, GammaClient
from polymarket_arb.report import build_report
from polymarket_arb.scoring import rank


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Scanner de arbitragem/valor Polymarket (read-only)")
    p.add_argument("--top", type=int, default=DEFAULT_SETTINGS.top_n)
    p.add_argument("--out", type=str, default="relatorio_polymarket.md")
    p.add_argument("--max-pages", type=int, default=10, help="páginas de eventos (Gamma)")
    p.add_argument("--min-liquidity", type=float, default=DEFAULT_SETTINGS.min_liquidity)
    p.add_argument("--min-volume", type=float, default=DEFAULT_SETTINGS.min_volume)
    p.add_argument("--fair-value", action="store_true", help="liga Engine B (requer backend)")
    return p.parse_args(argv)


def run(settings: Settings, *, max_pages: int, out_path: str, use_fair_value: bool) -> int:
    with GammaClient(settings) as gamma, ClobClient(settings) as clob:
        logger.info("Buscando eventos na Gamma...")
        events = gamma.fetch_events(max_pages=max_pages)
        n_markets = sum(len(e.markets) for e in events)
        logger.info("{} eventos / {} mercados no universo", len(events), n_markets)

        token_ids = required_token_ids(events)
        logger.info("Carregando {} order books no CLOB...", len(token_ids))
        books = clob.fetch_books(token_ids)
        logger.info("{} books carregados", len(books))

        opps = scan_structural(events, books, settings)
        logger.info("Engine A: {} oportunidades de arbitragem", len(opps))

        if use_fair_value:
            backend: ResearchBackend = NullBackend()  # Fases 2/3: SharpOdds / ClaudeCode
            all_markets = [m for e in events for m in e.markets]
            fv = scan_fair_value(all_markets, backend, books, settings)
            logger.info("Engine B ({}): {} oportunidades de valor", backend.name, len(fv))
            opps.extend(fv)

        near = near_misses(events, books, top=settings.top_n)

    ranked = rank(opps, settings)
    generated_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    report = build_report(
        ranked,
        generated_at=generated_at,
        n_markets_scanned=n_markets,
        settings=settings,
        near=near,
    )

    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(report)
    logger.info("Relatório gravado em {}", out_path)

    # resumo no stdout
    print(f"\n{len(ranked)} oportunidades ranqueadas. Top {min(settings.top_n, len(ranked))}:")
    for i, opp in enumerate(ranked[: settings.top_n], 1):
        print(
            f"  {i:2d}. [{opp.type.value:20s}] lucro_esp={opp.expected_profit_usd or 0:>10,.2f} "
            f"| {opp.title[:55]}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    settings = replace(
        DEFAULT_SETTINGS,
        top_n=args.top,
        min_liquidity=args.min_liquidity,
        min_volume=args.min_volume,
    )
    try:
        return run(
            settings,
            max_pages=args.max_pages,
            out_path=args.out,
            use_fair_value=args.fair_value,
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        logger.exception("Falha no scan: {}", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
