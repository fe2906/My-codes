"""
Bot de exemplo 3: job instável, para DEMONSTRAR as duas formas de falha que o supervisor trata.

  - queda: depois de um tempo aleatório o processo levanta uma exceção e morre. Quem religa é o PM2 (na hora,
    com espera crescente entre tentativas). Muitas quedas numa hora viram o alerta "instável" do vigia;
  - trava: o processo continua vivo, mas para de mandar batimento (como um bot preso esperando uma rede que
    não responde). O PM2 não percebe; quem religa é o vigia, depois de `max_min` sem sinal.

    python exemplos/bots/job_instavel.py --modo trava --min-seg 20 --max-seg 40
"""
from __future__ import annotations

import argparse
import logging
import os
import random
import sys
import time

try:
    from supervisor_servicos import cliente
except ImportError:  # rodando à mão, sem o PYTHONPATH que o PM2 define
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
    from supervisor_servicos import cliente

log = logging.getLogger("job-instavel")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--modo", choices=("misto", "queda", "trava"), default="misto")
    ap.add_argument("--min-seg", type=float, default=60, help="tempo mínimo até falhar")
    ap.add_argument("--max-seg", type=float, default=240, help="tempo máximo até falhar")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(name)s | %(levelname)s | %(message)s")
    rng = random.Random(args.seed)
    falha_em = time.time() + rng.uniform(args.min_seg, args.max_seg)
    modo = args.modo if args.modo != "misto" else rng.choice(("queda", "trava"))
    log.info("subiu; vai simular '%s' em %.0f s", modo, falha_em - time.time())
    while time.time() < falha_em:
        cliente.batimento("ok", vai_falhar_por=modo)
        time.sleep(5)
    if modo == "queda":
        raise RuntimeError("falha simulada: o PM2 deve religar este processo")
    log.warning("travado de propósito: o processo segue vivo, sem batimento (o vigia deve religar)")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
