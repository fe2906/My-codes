"""Estado compartilhado entre as threads de coleta e o servidor do painel, e o contexto de uma execução."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import caminhos
from ..regras import fmt_dur
from . import uso_api
from .historico import Historico

OLHANDO_SEG = 300            # "alguém está com a página aberta" = pedido nos últimos 5 min
CARENCIA_SEG = 120           # logo depois de ligar, seção ainda sem dado não é problema
PASTA_PAINEL = Path(os.path.abspath(__file__)).parent


class Estado:
    def __init__(self, inicio: float | None = None):
        self.trava = threading.Lock()
        self.inicio = time.time() if inicio is None else inicio
        self.dados: dict = {}
        self.quando: dict[str, float] = {}               # última coleta BOA de cada seção
        self.erros: dict[str, tuple[float, str]] = {}    # seção -> (desde quando falha, último erro)
        self.tentativa: dict[str, float] = {}            # última tentativa TERMINADA (boa ou ruim)
        self.intervalo: dict[str, float] = {}
        self.ultimo_acesso = 0.0

    def por(self, secao: str, valor) -> None:
        with self.trava:
            self.dados[secao] = valor
            self.quando[secao] = self.tentativa[secao] = time.time()
            self.erros.pop(secao, None)

    def erro(self, secao: str, texto: str) -> None:
        with self.trava:
            desde = self.erros.get(secao, (time.time(), ""))[0]
            self.erros[secao] = (desde, texto[:300])
            self.tentativa[secao] = time.time()

    def foto(self):
        with self.trava:
            return dict(self.dados), dict(self.quando), dict(self.erros)

    def olhando(self) -> bool:
        return time.time() - self.ultimo_acesso < OLHANDO_SEG

    def limite_atraso(self, secao: str) -> float:
        return max(3 * self.intervalo.get(secao, 60), 90)

    def parados(self) -> list[str]:
        """Seções cuja thread não termina uma tentativa há muito tempo (presa): só religar resolve."""
        agora = time.time()
        with self.trava:
            return [f"{s} (há {fmt_dur(agora - self.tentativa.get(s, self.inicio))})" for s, iv in self.intervalo.items()
                    if agora - self.tentativa.get(s, self.inicio) > max(4 * iv, 600)]


@dataclass
class Contexto:
    cfg: dict
    runtime: Path
    inventario: Path
    porta: int
    nome: str = ""                       # SUPERVISOR_SERVICO (vazio = rodando à mão: sem batimento)
    demo: Path | None = None             # PM2 e Agendador simulados
    dev: bool = False                    # relê o index.html a cada pedido
    estado: Estado = field(default_factory=Estado)
    hist: Historico | None = None
    uso: uso_api.Coletor | None = None
    pagina: bytes = b""

    def __post_init__(self):
        if self.hist is None:
            self.hist = Historico(self.runtime / "painel" / "historico.json")
        if self.uso is None:
            self.uso = uso_api.Coletor(self.runtime / "uso", (self.cfg.get("uso_api") or {}).get("precos"))

    def ler_pagina(self) -> bytes:
        if self.dev or not self.pagina:
            self.pagina = (PASTA_PAINEL / "index.html").read_bytes()
        return self.pagina


def carregar_config(caminho: Path | None = None) -> dict:
    caminho = Path(caminho or caminhos.arquivo_config_painel())
    try:
        cfg = json.loads(caminho.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    return cfg if isinstance(cfg, dict) else {}


def criar_contexto(cfg: dict | None = None) -> Contexto:
    cfg = carregar_config() if cfg is None else cfg
    porta = int(os.environ.get("SUPERVISOR_PAINEL_PORTA") or cfg.get("porta") or 8765)
    return Contexto(cfg=cfg, runtime=caminhos.pasta_runtime(), inventario=caminhos.arquivo_inventario(), porta=porta,
                    nome=os.environ.get("SUPERVISOR_SERVICO") or "", demo=caminhos.pasta_demo(),
                    dev=os.environ.get("SUPERVISOR_PAINEL_DEV") == "1")
