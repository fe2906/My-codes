"""
Biblioteca mínima para um bot falar com o supervisor (só biblioteca padrão).

    from supervisor_servicos import cliente
    cliente.batimento()                          # "estou vivo e trabalhando": chame a cada ciclo do bot
    cliente.batimento("processando", pedido=3)   # outros estados (ver ESTADOS)
    cliente.alerta("API de preços fora do ar")   # pede ao vigia para avisar, sem repetir o mesmo aviso
    cliente.notificar("Relatório diário pronto") # mensagem informativa, entregue pelos mesmos canais
    cliente.registrar_uso("modelo-x", entrada=1200, saida=350)   # consumo de API (ex.: LLM), para o painel

O nome do serviço vem de SUPERVISOR_SERVICO (o PM2 define a partir do inventário).
Os arquivos ficam em disco LOCAL (SUPERVISOR_RUNTIME): uma queda do drive de rede não vira falso alarme.
**Nada aqui levanta exceção**: o monitoramento nunca pode derrubar o bot.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import sys
import time
import uuid
from pathlib import Path

from . import caminhos
from .util import anexar_linha, gravar_json_atomico

ESTADOS = {
    "ok": "trabalhando normalmente",
    "processando": "ocupado com uma tarefa (normal)",
    "iniciando": "subindo (normal)",
    "aguardando_acao": "precisa de uma pessoa (login, token expirado, confirmação): o vigia alerta e NÃO religa",
    "degradado": "funcionando com falhas: aparece no status e no painel",
}
NIVEIS_ALERTA = ("info", "aviso", "grave", "critico")

_ultimo: dict[str, tuple[str, float]] = {}


def nome_servico(servico: str | None = None) -> str:
    return servico or os.environ.get("SUPERVISOR_SERVICO") or Path(sys.argv[0]).stem or "desconhecido"


def batimento(estado: str = "ok", servico: str | None = None, minimo_seg: float = 10, **info) -> None:
    """Registra que o serviço está vivo. Grava no máximo 1x a cada `minimo_seg` se o estado não mudou (bots com
    ciclo curto não precisam gravar a cada volta). `info` aparece no painel (ex.: ultima_execucao=...)."""
    nome = nome_servico(servico)
    agora = time.time()
    anterior = _ultimo.get(nome)
    if anterior and anterior[0] == estado and agora - anterior[1] < minimo_seg:
        return
    try:
        gravar_json_atomico(caminhos.pasta_batimentos() / f"{nome}.json", {
            "servico": nome, "estado": estado, "ts": agora,
            "quando": dt.datetime.now().isoformat(timespec="seconds"),
            "pid": os.getpid(), "maquina": socket.gethostname(), "info": info,
        }, tentativas=4, espera=0.05)
        _ultimo[nome] = (estado, agora)
    except Exception:  # noqa: BLE001 - de propósito: o batimento nunca derruba o bot
        pass


def alerta(texto: str, nivel: str = "grave", servico: str | None = None, chave: str | None = None) -> None:
    """Pede ao vigia para avisar pelos canais configurados. `chave` agrupa repetições do mesmo problema: o mesmo
    aviso só sai de novo depois de `repetir_alerta_horas` (inventário)."""
    nome = nome_servico(servico)
    try:
        gravar_json_atomico(caminhos.pasta_fila_alertas() / f"{time.time():.3f}_{uuid.uuid4().hex[:6]}.json", {
            "servico": nome, "nivel": nivel if nivel in NIVEIS_ALERTA else "grave", "texto": str(texto),
            "chave": chave or f"{nome}:{str(texto)[:60]}", "quando": dt.datetime.now().isoformat(timespec="seconds"),
        }, tentativas=4, espera=0.05)
    except Exception:  # noqa: BLE001
        pass


def notificar(texto: str, servico: str | None = None, assunto: str | None = None) -> None:
    """Mensagem informativa (ex.: 'relatório pronto'): sem controle de repetição, nível 'info'."""
    nome = nome_servico(servico)
    try:
        gravar_json_atomico(caminhos.pasta_fila_alertas() / f"{time.time():.3f}_{uuid.uuid4().hex[:6]}.json", {
            "servico": nome, "nivel": "info", "texto": str(texto), "assunto": assunto,
            "chave": f"{nome}:info:{uuid.uuid4().hex}", "quando": dt.datetime.now().isoformat(timespec="seconds"),
        }, tentativas=4, espera=0.05)
    except Exception:  # noqa: BLE001
        pass


def registrar_uso(modelo: str, entrada: int = 0, saida: int = 0, cache_lido: int = 0, cache_escrita: int = 0,
                  servico: str | None = None) -> None:
    """Uma chamada a uma API paga por token (ex.: um LLM). O painel soma por serviço e modelo e calcula o custo
    equivalente com a tabela de preços do painel.json. Um arquivo por serviço por dia (um processo só escreve
    em cada arquivo: sem disputa de escrita)."""
    nome = nome_servico(servico)
    try:
        agora = dt.datetime.now()
        linha = json.dumps({"ts": time.time(), "quando": agora.isoformat(timespec="seconds"), "servico": nome,
                            "modelo": str(modelo), "entrada": int(entrada), "saida": int(saida),
                            "cache_lido": int(cache_lido), "cache_escrita": int(cache_escrita)}, ensure_ascii=False)
        anexar_linha(caminhos.pasta_uso() / f"{nome}_{agora:%Y%m%d}.jsonl", linha, max_bytes=50 * 1024 * 1024)
    except Exception:  # noqa: BLE001
        pass
