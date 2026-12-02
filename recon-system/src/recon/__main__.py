"""
Linha de comando.

    python -m recon servir [--abrir] [--porta 8780]       sobe a API + front
    python -m recon conciliar --fundo ALFA [--data AAAA-MM-DD] [--json]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import threading
import webbrowser

from .calendario import Calendario
from .config import carregar_config
from .logs import configurar_logging
from .motor import Conciliador

log = logging.getLogger("recon")


def _servir(args, config) -> int:
    import uvicorn

    from .api import criar_app

    host, porta = args.host or config.host, args.porta or config.porta
    url = f"http://{host}:{porta}"
    if args.abrir:
        threading.Timer(2.0, webbrowser.open, args=(url,)).start()
    log.info("Recon System em %s (Ctrl+C para parar)", url)
    uvicorn.run(criar_app(config), host=host, port=porta, log_level="warning")
    return 0


def _conciliar(args, config) -> int:
    conc = Conciliador.de_config(config)
    if args.data:
        data = dt.date.fromisoformat(args.data)
    else:
        data = config.data_padrao or Calendario(conc.sistema.feriados).d_menos_1()
    res = conc.conciliar(args.fundo, data)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    print(f"\n{res['fund']['label']} | {res['date']} | {res['n_diff_total']} divergência(s)")
    for nome, f in res["sources"].items():
        print(f"  fonte {nome:<7} {'OK  ' if f['ok'] else 'ERRO'} {f.get('error', '')}")
        for aviso in f.get("avisos") or []:
            print(f"          aviso: {aviso}")
    for cl in res["classes"]:
        print(f"\n[{cl['name']}] {cl['n_diff']} divergência(s)")
        for r in cl["rows"]:
            if r["status"] == "ok":
                continue
            qtds = " | ".join(f"{k} {r[c]:>8,.0f}" for k, c in (("ADM", "qty_adm"), ("Sis", "qty_sis"),
                                                                   ("Brk", "qty_brk")) if r[c] is not None)
            print(f"  {r['status']:<4} {r['ativo']:<10} {qtds}  {r['motivo']}")
    for e in res["errors"]:
        print(f"  erro: {e}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="recon", description="Conciliação 3-vias de carteiras")
    p.add_argument("--config", help="arquivo YAML (padrão: config/config.yaml ou config.example.yaml)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("servir", help="sobe a API e o front")
    s.add_argument("--host")
    s.add_argument("--porta", type=int)
    s.add_argument("--abrir", action="store_true", help="abre o navegador")
    c = sub.add_parser("conciliar", help="concilia um fundo e imprime as divergências")
    c.add_argument("--fundo", required=True)
    c.add_argument("--data", help="AAAA-MM-DD (padrão: data_padrao da config ou D-1)")
    c.add_argument("--json", action="store_true", help="imprime o resultado completo em JSON")
    args = p.parse_args(argv)

    config = carregar_config(args.config)
    configurar_logging(config.caminhos.log)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    return _servir(args, config) if args.cmd == "servir" else _conciliar(args, config)


if __name__ == "__main__":
    sys.exit(main())
