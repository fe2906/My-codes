"""Linha de comando: python -m risk_engine [--config config/config.yaml] <comando>

Comandos:
  tudo            pipeline completo (dados -> núcleo R -> espelho Python -> cauda -> limites
                  -> resgates -> paridade -> relatório). --sem-r roda só o lado Python.
  gerar-dados     (re)gera os dados sintéticos em exemplos/
  nucleo-r        roda só o núcleo R
  espelho         roda só o espelho Python das métricas do núcleo
  cauda           ES t-Student / EVT e contribuição de cauda
  limites         controle de limites e atualização dos rompimentos
  resgates        matriz de resgates e cobertura
  paridade        compara outputs/r com outputs/python
  relatorio       monta outputs/relatorio.html com o que já foi calculado
  rompimentos     listar | justificar ID --por P --texto T --reenquadramento AAAA-MM-DD | aprovar ID --por P
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date
from pathlib import Path

from . import pipeline
from . import rompimentos as rmp
from .config import carregar_config

RAIZ = Path(os.path.abspath(__file__)).parents[2]


def configurar_log(pasta: Path, verboso: bool = False) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    try:  # console do Windows em cp1252/cp850 quebra acentos; o .bat usa chcp 65001
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")
    raiz = logging.getLogger()
    raiz.handlers.clear()
    raiz.setLevel(logging.DEBUG if verboso else logging.INFO)
    for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(pasta / "execucao.log", encoding="utf-8")):
        h.setFormatter(fmt)
        raiz.addHandler(h)
    for ruidoso in ("matplotlib", "numexpr", "urllib3"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="risk_engine", description="Risco de mercado e liquidez (núcleo R + Python)")
    ap.add_argument("--config", default=str(RAIZ / "config" / "config.yaml"))
    ap.add_argument("-v", "--verboso", action="store_true")
    sub = ap.add_subparsers(dest="comando", required=True)
    t = sub.add_parser("tudo")
    t.add_argument("--sem-r", action="store_true", help="não roda o núcleo R (usa o espelho Python)")
    t.add_argument("--refazer-dados", action="store_true", help="regera os dados sintéticos antes")
    g = sub.add_parser("gerar-dados")
    g.add_argument("--forcar", action="store_true", help="sobrescreve os arquivos de exemplos/")
    for nome in ("nucleo-r", "espelho", "cauda", "resgates", "paridade", "relatorio"):
        sub.add_parser(nome)
    lm = sub.add_parser("limites")
    lm.add_argument("--data", help="data de referência AAAA-MM-DD (padrão: última data da cota)")
    rp = sub.add_parser("rompimentos")
    rs = rp.add_subparsers(dest="acao", required=True)
    rs.add_parser("listar")
    j = rs.add_parser("justificar")
    j.add_argument("id")
    j.add_argument("--por", required=True)
    j.add_argument("--texto", required=True)
    j.add_argument("--reenquadramento", required=True, help="AAAA-MM-DD")
    a = rs.add_parser("aprovar")
    a.add_argument("id")
    a.add_argument("--por", required=True)
    for p in (j, a):
        p.add_argument("--data", help="data do registro (padrão: hoje)")
    return ap


def _rompimentos(cfg, args) -> int:
    arq = cfg.caminho(cfg.limites.arquivo_estado)
    estado = rmp.carregar(arq)
    if args.acao == "listar":
        if not estado["ativos"]:
            print("Nenhum rompimento ativo.")
        for e in estado["ativos"].values():
            print(f"{e['id']}: {e['status']} | valor {e['valor']:.4g} | desde {e['detectado_em']} | "
                  f"justificado por {e.get('justificado_por') or '-'} | aprovações {e.get('aprovacoes') or '-'}")
        return 0
    hoje = date.fromisoformat(args.data) if args.data else date.today()
    try:
        if args.acao == "justificar":
            e = rmp.justificar(estado, args.id, args.por, args.texto, args.reenquadramento, cfg.limites.aprovacao, hoje)
        else:
            e = rmp.aprovar(estado, args.id, args.por, cfg.limites.aprovacao, hoje)
    except rmp.ErroTransicao as exc:
        print(f"ERRO: {exc}")
        return 2
    rmp.salvar(estado, arq)
    print(f"ok: {e['id']} agora está '{e['status']}' (aprovações: {', '.join(e['aprovacoes']) or '-'})")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    cfg = carregar_config(args.config)
    if args.comando == "rompimentos":
        return _rompimentos(cfg, args)
    configurar_log(cfg.pasta_saida, args.verboso)
    log = logging.getLogger("risk_engine")
    try:
        if args.comando == "tudo":
            ok = pipeline.tudo(cfg, sem_r=args.sem_r, refazer_dados=args.refazer_dados)
            return 0 if ok else 3
        if args.comando == "gerar-dados":
            pipeline.garantir_dados(cfg, forcar=args.forcar)
        elif args.comando == "nucleo-r":
            pipeline.etapa_nucleo_r(cfg)
        elif args.comando == "espelho":
            pipeline.etapa_espelho(cfg)
        elif args.comando == "cauda":
            pipeline.etapa_cauda(cfg)
        elif args.comando == "limites":
            pipeline.etapa_limites(cfg, date.fromisoformat(args.data) if args.data else None)
        elif args.comando == "resgates":
            pipeline.etapa_resgates(cfg)
        elif args.comando == "paridade":
            return 0 if pipeline.etapa_paridade(cfg)[2] else 3
        elif args.comando == "relatorio":
            pipeline.etapa_relatorio(cfg)
    except Exception:
        log.exception("falha em '%s'", args.comando)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
