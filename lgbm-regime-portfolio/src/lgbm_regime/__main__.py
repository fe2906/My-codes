"""Linha de comando: python -m lgbm_regime --config config/config.yaml"""
from __future__ import annotations

import argparse
import sys

from .config import carregar_config
from .pipeline import configurar_log, executar


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lgbm_regime", description=__doc__)
    p.add_argument("--config", default="config/config.yaml", help="arquivo YAML de configuração")
    p.add_argument("--refazer", action="store_true", help="ignora resultados salvos e refaz o backtest inteiro")
    p.add_argument("--ultimos", type=int, default=None, help="simula só os N últimos rebalanceamentos (teste rápido)")
    p.add_argument("--sem-otimizacao", action="store_true",
                   help="nunca roda o Optuna: usa os best_params_*.csv existentes (ou os padrões / os do ano anterior)")
    p.add_argument("--trials", type=int, default=None, help="sobrescreve otimizacao.trials")
    p.add_argument("--sem-recomendacao", action="store_true", help="não gera a próxima carteira")
    args = p.parse_args(argv)

    cfg = carregar_config(args.config)
    if args.trials is not None:
        cfg.otimizacao.trials = args.trials
    if args.sem_otimizacao:
        cfg.otimizacao.trials = 0
    configurar_log(cfg)
    executar(cfg, retomar=not args.refazer, ultimas=args.ultimos, recomendar=not args.sem_recomendacao)
    return 0


if __name__ == "__main__":
    sys.exit(main())
