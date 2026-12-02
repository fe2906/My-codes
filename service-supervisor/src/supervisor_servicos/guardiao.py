"""
Guardião: o que a tarefa agendada do Windows roda a cada 10 minutos (e ao entrar no Windows).

O vigia vigia os bots; o guardião vigia o PM2 e o vigia:
  1. `pm2 ping` sobe o daemon do PM2 se ele caiu;
  2. lê a lista do PM2: **se a leitura falhar, não faz nada** (no original, falha de leitura virava "todos
     ausentes" e ele mandava iniciar todos, o que religa os que estavam rodando);
  3. inicia SÓ o que está ativo no inventário e falta no PM2 (serviço com erro no próprio bloco fica de fora);
  4. religa o vigia se ele estiver 'online' mas mudo há mais de 5 min (ou em 'errored').
Idempotente e silencioso: tudo vai para guardiao.log. Registrar a tarefa: instalar\\2_agendar_guardiao.ps1.
"""
from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

from . import caminhos, inventario
from .pm2 import ErroPM2
from .regras import uptime_seg
from .util import anexar_linha, ler_json_obj

LIMITE_VIGIA_MUDO_SEG = 5 * 60


def faltando(esperados: list[str], procs: dict) -> list[str]:
    return [n for n in esperados if n not in procs]


def vigia_precisa_religar(bat: dict | None, proc_vigia: dict | None, agora: float) -> bool:
    """Ausente entra em 'faltando'; parado de propósito ('stopped') é respeitado."""
    if proc_vigia is None:
        return False
    status = proc_vigia.get("status")
    if status == "errored":                              # o PM2 desistiu de religar
        return True
    if status != "online":
        return False
    up = uptime_seg(proc_vigia, agora)
    if up is not None and up < LIMITE_VIGIA_MUDO_SEG:   # acabou de subir: ainda não bateu
        return False
    try:
        ts = float((bat or {})["ts"])
    except (KeyError, TypeError, ValueError):
        return True                                      # online há mais de 5 min e nunca bateu: travado
    return agora - ts > LIMITE_VIGIA_MUDO_SEG


def executar(pm2, arq_inventario: Path | None = None, agora=time.time) -> list[str]:
    notas: list[str] = []

    def anotar(msg: str) -> None:
        notas.append(msg)
        try:
            anexar_linha(caminhos.log_guardiao(), f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", max_bytes=1024 * 1024)
        except OSError:
            pass

    try:
        try:
            pm2.ping()
        except ErroPM2 as e:
            anotar(f"ERRO: o PM2 não respondeu ao ping ({str(e)[:200]})")
            return notas
        try:
            procs = pm2.processos()
        except ErroPM2 as e:
            anotar(f"ERRO: não consegui ler a lista do PM2 ({str(e)[:200]}); nada foi iniciado")
            return notas
        barrados: set[str] = set()
        try:
            inv = inventario.carregar(arq_inventario)
            esperados = inventario.nomes_esperados(inv)
            barrados = inventario.bloqueados(inventario.validar(inv))
        except inventario.InventarioInvalido as e:
            anotar(f"ERRO: inventário inválido ({str(e)[:200]}); só garanto o vigia")
            esperados = [caminhos.NOME_VIGIA]
        falta = faltando(esperados, procs)
        sem_subir = [n for n in falta if n in barrados]
        falta = [n for n in falta if n not in barrados]
        if sem_subir:
            anotar(f"AVISO: com erro no inventário, não iniciados: {', '.join(sem_subir)} (rode: supervisor validar)")
        if falta:
            ok, detalhe = pm2.iniciar(falta)
            pm2.salvar()
            anotar(f"iniciados: {', '.join(falta)}" if ok else f"ERRO: falhou ao iniciar {', '.join(falta)}: {detalhe[:200]}")
        bat = ler_json_obj(caminhos.pasta_batimentos() / f"{caminhos.NOME_VIGIA}.json")
        if caminhos.NOME_VIGIA not in falta and vigia_precisa_religar(bat, procs.get(caminhos.NOME_VIGIA), agora()):
            ok, detalhe = pm2.reiniciar(caminhos.NOME_VIGIA)
            anotar("vigia mudo há mais de 5 min: religado" if ok else f"ERRO: não consegui religar o vigia: {detalhe[:200]}")
    except Exception as e:  # noqa: BLE001 - a tarefa agendada nunca pode quebrar com erro na tela
        anotar(f"ERRO: {type(e).__name__}: {str(e)[:200]}")
    return notas
