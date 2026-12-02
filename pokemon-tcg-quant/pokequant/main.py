# -*- coding: utf-8 -*-
"""
CLI do PokemonTCG_Quant.

Uso tipico:
  python -m pokequant.main init                 # cria DB + baixa catalogo
  python -m pokequant.main backfill             # historico semanal desde fev/2024
  python -m pokequant.main run                  # rodada completa (a semanal)
  python -m pokequant.main report               # regera relatorio do ultimo estado
  python -m pokequant.main status               # contagens do banco
  python -m pokequant.main ppt-probe            # inspeciona JSON do PokemonPriceTracker
"""
from __future__ import annotations

import sys
import json
import logging
import argparse
import datetime as dt

from . import config, db
from .sources import tcgcsv, pokemontcg, pokemonpricetracker, population


def _setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(config.DATA_DIR / "pokequant.log", encoding="utf-8"),
        ],
    )


log = logging.getLogger("pokequant.main")


# --------------------------------------------------------------------------- #
def cmd_init(args):
    db.init_db()
    log.info("Banco inicializado em %s", config.DB_PATH)
    tcgcsv.sync_catalog()
    if args.backfill:
        tcgcsv.backfill_history(step_days=args.step, max_snapshots=args.max)
    with db.connect() as conn:
        log.info("Contagens: %s", db.counts(conn))


def cmd_backfill(args):
    db.init_db()
    tcgcsv.backfill_history(step_days=args.step, max_snapshots=args.max)


def cmd_collect(args):
    db.init_db()
    tcgcsv.sync_catalog()
    tcgcsv.sync_today_prices()
    if config.ENABLE_POKEMONTCG_IO:
        pokemontcg.enrich()
    # PPT roda na fase de analise (precisa dos candidatos ja pontuados).


def _candidate_ids(sdf, per_horizon: int, cap: int) -> list[int]:
    """Uniao dos top-N por horizonte (dedup, preservando ordem), limitada a cap."""
    seen, out = set(), []
    for h in ("short", "medium", "long"):
        top = sdf.sort_values(f"score_{h}", ascending=False).head(per_horizon)
        for cid in top["card_id"].tolist():
            cid = int(cid)
            if cid not in seen:
                seen.add(cid)
                out.append(cid)
    return out[:cap]


def _analyze_and_report():
    from . import features, scoring, report
    run_date = dt.date.today().isoformat()
    fdf = features.build_features()
    sdf = scoring.compute_scores(fdf)

    # PPT (pago): graded + liquidez real so p/ os melhores candidatos, depois re-scora.
    if config.ENABLE_PPT:
        cand = _candidate_ids(sdf, config.PPT_CANDIDATE_PER_HORIZON,
                              config.PPT_MAX_CARDS)
        log.info("PPT: buscando graded p/ %d candidatos", len(cand))
        if pokemonpricetracker.sync_for_cards(cand):
            fdf = features.build_features()
            sdf = scoring.compute_scores(fdf)

    # Populacao PSA (opt-in): busca so das top-N do longo prazo e reprocessa.
    if config.ENABLE_PSA_POPULATION:
        top_long = scoring.top_n(sdf, "long", config.TOP_N_PER_HORIZON)
        ids = [int(x) for x in top_long["card_id"].tolist()]
        if population.sync_for_cards(ids):
            fdf = features.build_features()
            sdf = scoring.compute_scores(fdf)

    # Persiste scores da rodada.
    rows = []
    for h in ("short", "medium", "long"):
        for _, r in sdf.iterrows():
            rows.append({
                "run_date": run_date, "card_id": int(r["card_id"]),
                "horizon": h, "score": float(r[f"score_{h}"]),
                "rank": int(r[f"rank_{h}"]),
                "subscores": r.get(f"subscores_{h}", "{}"),
            })
    with db.connect() as conn:
        db.clear_scores_for_run(conn, run_date)
        db.save_scores(conn, rows)
        db.record_run(conn, run_id=dt.datetime.now().strftime("%Y%m%d%H%M%S"),
                      run_date=run_date, status="ok",
                      notes=f"{len(sdf)} cartas")

    # Relatorio UNICO (dashboard com abas): consolida rankings + ciclo de vida +
    # fatores + dormentes + arbitragem de gradacao numa pagina so.
    from . import dashboard
    path = dashboard.generate(sdf)
    return path


def cmd_run(args):
    db.init_db()
    log.info("=== Rodada semanal iniciada ===")
    tcgcsv.sync_catalog()
    tcgcsv.sync_today_prices()
    if config.ENABLE_POKEMONTCG_IO:
        pokemontcg.enrich()
    # PPT (graded/liquidez) roda dentro de _analyze_and_report, sobre candidatos.
    path = _analyze_and_report()
    log.info("=== Rodada concluida. Relatorio: %s ===", path)
    print(f"\nRelatorio: {path}")


def cmd_report(args):
    path = _analyze_and_report()
    print(f"\nRelatorio: {path}")


def cmd_lifecycle(args):
    from . import lifecycle
    db.init_db()
    path = lifecycle.run(top_n=args.top)
    print(f"\nRelatorio de ciclo de vida: {path}")


def cmd_factors(args):
    from . import factors
    db.init_db()
    path = factors.run(top_n=args.top)
    print(f"\nRelatorio de fatores: {path}")


def cmd_liga_scan(args):
    """Varre a LigaPokemon (roda na SUA maquina, IP BR) e cacheia precos ING/NM."""
    from .sources import ligapokemon
    from . import arbliga
    db.init_db()
    if args.card:
        cards = [{"card_id": -1, "name": args.card, "number": args.number or ""}]
    else:
        cards = arbliga.candidates(n=args.limit)
        log.info("Liga: %d cartas candidatas (mais liquidas na faixa de revenda)",
                 len(cards))
    n = ligapokemon.scan(cards, debug=args.debug)
    print(f"\nLiga scan: {n} cartas com preco ING/NM. "
          f"{'Debug em data/liga_debug/' if args.debug else ''}")


def cmd_status(args):
    db.init_db()
    with db.connect() as conn:
        print(json.dumps(db.counts(conn), indent=2))
        last = conn.execute(
            "SELECT * FROM runs ORDER BY run_date DESC LIMIT 5").fetchall()
        print("\nUltimas rodadas:")
        for r in last:
            print(f"  {r['run_date']}  {r['status']}  {r['notes']}")


def cmd_ppt_probe(args):
    if not config.PPT_API_KEY:
        print("Defina PPT_API_KEY para inspecionar o PokemonPriceTracker.")
        return
    data = pokemonpricetracker.probe()
    print(json.dumps(data, indent=2)[:4000])


# --------------------------------------------------------------------------- #
def build_parser():
    p = argparse.ArgumentParser(prog="pokequant")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="cria DB e baixa catalogo")
    pi.add_argument("--backfill", action="store_true",
                    help="tambem baixa historico")
    pi.add_argument("--step", type=int, default=7)
    pi.add_argument("--max", type=int, default=None)
    pi.set_defaults(func=cmd_init)

    pb = sub.add_parser("backfill", help="baixa historico (arquivos .7z)")
    pb.add_argument("--step", type=int, default=7, help="dias entre snapshots")
    pb.add_argument("--max", type=int, default=None, help="limite de snapshots")
    pb.set_defaults(func=cmd_backfill)

    pc = sub.add_parser("collect", help="so coleta (sem analise)")
    pc.set_defaults(func=cmd_collect)

    pr = sub.add_parser("run", help="rodada semanal completa")
    pr.set_defaults(func=cmd_run)

    prep = sub.add_parser("report", help="regera relatorio do estado atual")
    prep.set_defaults(func=cmd_report)

    pl = sub.add_parser("lifecycle", help="detecta padrao pico->crash->recuperacao")
    pl.add_argument("--top", type=int, default=10, help="cartas por categoria")
    pl.set_defaults(func=cmd_lifecycle)

    pf = sub.add_parser("factors", help="descobre fatores de valorizacao + oportunidades")
    pf.add_argument("--top", type=int, default=30, help="oportunidades recentes")
    pf.set_defaults(func=cmd_factors)

    pl2 = sub.add_parser("liga-scan", help="varre a LigaPokemon (roda na sua maquina, IP BR)")
    pl2.add_argument("--debug", action="store_true", help="salva HTML/screenshot/xhr da 1a carta")
    pl2.add_argument("--card", type=str, default=None, help="nome de UMA carta (teste)")
    pl2.add_argument("--number", type=str, default=None, help="numero da carta, ex 125/197")
    pl2.add_argument("--limit", type=int, default=None, help="qtd de candidatas")
    pl2.set_defaults(func=cmd_liga_scan)

    ps = sub.add_parser("status", help="contagens do banco")
    ps.set_defaults(func=cmd_status)

    pp = sub.add_parser("ppt-probe", help="inspeciona JSON do PPT")
    pp.set_defaults(func=cmd_ppt_probe)
    return p


def main(argv=None):
    _setup_logging()
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
