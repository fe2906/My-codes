"""
Bot de exemplo 2: relatório diário (agendado dentro de um serviço 24h).

Fica de pé o dia todo mandando batimento; no horário `--hora` (uma vez por dia) lê o CSV do coletor de preços,
monta um resumo e manda pelos canais de alerta (cliente.notificar). Também registra o consumo de API de um
"resumo por LLM" SIMULADO: nenhuma API é chamada; os tokens são uma estimativa (caracteres / 4), só para
alimentar a seção de consumo do painel.

    python exemplos/bots/relatorio_diario.py --agora              # gera o relatório já e continua rodando
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import os
import sys
import time

try:
    from supervisor_servicos import caminhos, cliente
except ImportError:  # rodando à mão, sem o PYTHONPATH que o PM2 define
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
    from supervisor_servicos import caminhos, cliente
from supervisor_servicos.regras import hora_do_dia

log = logging.getLogger("relatorio-diario")


def arquivo_estado():
    return caminhos.pasta_runtime() / "exemplos" / "relatorio_estado.json"


def ler_estado() -> dict:
    try:
        return json.loads(arquivo_estado().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def montar_resumo(dia: dt.date) -> str:
    arq = caminhos.pasta_runtime() / "exemplos" / f"precos_{dia:%Y%m%d}.csv"
    try:
        with open(arq, encoding="utf-8") as f:
            linhas = list(csv.reader(f))
    except OSError:
        return f"Relatório de {dia:%d/%m}: sem cotações do dia (o coletor não gravou nada). n/d"
    if len(linhas) < 3:
        return f"Relatório de {dia:%d/%m}: cotações insuficientes ({max(0, len(linhas) - 1)} linha(s)). n/d"
    cab, primeira, ultima = linhas[0], linhas[1], linhas[-1]
    partes = [f"Relatório de {dia:%d/%m} ({len(linhas) - 1} coletas):"]
    for i, ativo in enumerate(cab[1:], start=1):
        try:
            v0, v1 = float(primeira[i]), float(ultima[i])
            partes.append(f"- {ativo}: {v1:.2f} ({(v1 / v0 - 1) * 100:+.2f}% no dia)")
        except (ValueError, IndexError, ZeroDivisionError):
            partes.append(f"- {ativo}: n/d")
    return "\n".join(partes)


def gerar(dia: dt.date) -> None:
    cliente.batimento("processando", tarefa="relatório do dia")
    texto = montar_resumo(dia)
    # "resumo por LLM" SIMULADO (triagem num modelo rápido + texto num modelo grande): estimativa de tokens,
    # nenhuma chamada externa. Num bot de verdade, os números vêm do 'usage' da resposta da API.
    cliente.registrar_uso("modelo-rapido", entrada=len(texto) // 4 + 3000, saida=200)
    cliente.registrar_uso("modelo-grande", entrada=len(texto) // 4 + 900, saida=len(texto) // 4 + 120,
                          cache_lido=2400)
    cliente.notificar(texto, assunto=f"Relatório diário {dia:%d/%m}")
    agora = dt.datetime.now().isoformat(timespec="seconds")
    arq = arquivo_estado()
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(json.dumps({"ultima_execucao": agora, "dia": dia.isoformat()}), encoding="utf-8")
    log.info("relatório de %s entregue ao vigia", dia)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--hora", default="18:00")
    ap.add_argument("--agora", action="store_true", help="gera o relatório na partida")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(name)s | %(levelname)s | %(message)s")
    hora = hora_do_dia(args.hora)
    if hora is None:
        log.error("horário inválido: %s (use HH:MM)", args.hora)
        return 2
    if args.agora:
        gerar(dt.date.today())
    while True:
        agora = dt.datetime.now()
        if agora.time() >= hora and ler_estado().get("dia") != agora.date().isoformat():
            gerar(agora.date())
        cliente.batimento("ok", proximo=f"{args.hora}")
        time.sleep(30)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
