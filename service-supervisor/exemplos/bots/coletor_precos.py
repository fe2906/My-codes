"""
Bot de exemplo 1: coletor de preços (loop contínuo).

Gera cotações SINTÉTICAS (passeio aleatório; nenhuma API de verdade é chamada) a cada `--intervalo` segundos,
grava em <runtime>/exemplos/precos_AAAAMMDD.csv e manda um batimento a cada ciclo. Com `--falha-a-cada N`, a
"fonte" falha a cada N ciclos: o bot pede um alerta ao vigia e passa a 'degradado' até a fonte voltar.

    python exemplos/bots/coletor_precos.py --intervalo 5          # roda à mão (Ctrl+C para sair)
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import logging
import os
import random
import sys
import time

try:
    from supervisor_servicos import caminhos, cliente
except ImportError:  # rodando à mão, sem o PYTHONPATH que o PM2 define
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
    from supervisor_servicos import caminhos, cliente

log = logging.getLogger("coletor-precos")
ATIVOS = {"ATIVO_A": 100.0, "ATIVO_B": 42.0, "ATIVO_C": 7.5}      # fictícios


def coletar(precos: dict[str, float], rng: random.Random) -> dict[str, float]:
    """A 'fonte': um passeio aleatório (desvio de ~0,15% por coleta)."""
    return {k: round(v * (1 + rng.gauss(0, 0.0015)), 4) for k, v in precos.items()}


def gravar(precos: dict[str, float]) -> None:
    pasta = caminhos.pasta_runtime() / "exemplos"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / f"precos_{dt.date.today():%Y%m%d}.csv"
    novo = not arq.exists()
    with open(arq, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if novo:
            w.writerow(["quando", *precos])
        w.writerow([dt.datetime.now().isoformat(timespec="seconds"), *precos.values()])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--intervalo", type=float, default=30)
    ap.add_argument("--falha-a-cada", type=int, default=0, help="a fonte falha a cada N ciclos (0 = nunca)")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(name)s | %(levelname)s | %(message)s")
    rng = random.Random(args.seed)
    precos = dict(ATIVOS)
    cliente.batimento("iniciando")
    ciclo = 0
    while True:
        ciclo += 1
        if args.falha_a_cada and ciclo % args.falha_a_cada == 0:
            log.warning("fonte de preços sem resposta (simulado)")
            cliente.alerta("Fonte de preços sem resposta: usando a última cotação.", nivel="aviso",
                           chave="coletor-precos:fonte")
            cliente.batimento("degradado", motivo="fonte sem resposta")
        else:
            precos = coletar(precos, rng)
            gravar(precos)
            cliente.batimento("ok", ultima_execucao=dt.datetime.now().isoformat(timespec="seconds"), ativos=len(precos))
            log.info("ciclo %s: %s", ciclo, precos)
        time.sleep(args.intervalo)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
