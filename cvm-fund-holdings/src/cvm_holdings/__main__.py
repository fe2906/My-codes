"""Linha de comando.

    python -m cvm_holdings --config config/config.yaml                      # todas as etapas
    python -m cvm_holdings --config config/exemplo.yaml                     # demonstração offline (sintético)
    python -m cvm_holdings --config config/config.yaml --etapas estimar relatorio
    python -m cvm_holdings --config config/config.yaml --top-n 20 --data-referencia 2026-11-30
"""
from __future__ import annotations

import argparse
import logging
import sys

from .config import carregar_config, validar
from .pipeline import ETAPAS, configurar_log, executar


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cvm_holdings",
                                description="Estima a carteira atual de fundos de ações a partir dos dados da CVM.")
    p.add_argument("--config", default="config/config.yaml", help="arquivo YAML de configuração")
    p.add_argument("--etapas", nargs="+", choices=ETAPAS, default=None,
                   help="etapas a rodar (padrão: todas, na ordem %s)" % " -> ".join(ETAPAS))
    p.add_argument("--top-n", type=int, default=None, help="sobrescreve universo.top_n")
    p.add_argument("--cnpj", action="append", default=None,
                   help="analisa só este fundo (repita a opção para vários); substitui o top N")
    p.add_argument("--data-referencia", default=None, help="AAAA-MM-DD: 'hoje' da execução (padrão: config ou hoje)")
    p.add_argument("--forcar-cadastro", action="store_true", help="baixa o cadastro mesmo se recente")
    p.add_argument("--sem-backtest", action="store_true", help="pula o backtest")
    p.add_argument("--detalhado", action="store_true", help="log em nível DEBUG")
    args = p.parse_args(argv)

    cfg = carregar_config(args.config)
    if args.top_n is not None:
        cfg.universo.top_n = args.top_n
    if args.cnpj:
        cfg.universo.cnpjs = args.cnpj
    if args.data_referencia:
        cfg.data_referencia = args.data_referencia
    if args.sem_backtest:
        cfg.backtest.ativo = False
    validar(cfg)
    configurar_log(cfg, logging.DEBUG if args.detalhado else logging.INFO)
    try:
        executar(cfg, args.etapas, forcar_cadastro=args.forcar_cadastro)
    except Exception:
        logging.getLogger("cvm_holdings").exception("execução interrompida")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
