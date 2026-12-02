"""
Canais de alerta plugáveis.

| tipo      | O que faz                                                                     | Segredos            |
|-----------|-------------------------------------------------------------------------------|---------------------|
| `log`     | uma linha JSON por mensagem num arquivo (histórico de alertas)                | nenhum              |
| `arquivo` | um .txt por mensagem numa pasta: caixa de saída para outro programa entregar  | nenhum              |
| `email`   | SMTP (STARTTLS ou SSL); servidor, usuário e senha vêm de variáveis de ambiente | só por ambiente     |
| `webhook` | POST JSON (Slack, Teams, Discord, um bot próprio...); URL vem do ambiente      | só por ambiente     |

Regras de escolha (função `selecionar`):
  - `nivel_minimo`: o canal só recebe mensagens daquele nível para cima (ex.: e-mail só para 'grave');
  - `depende_de`: o canal depende de um serviço supervisionado (ex.: um bot de chat que entrega as mensagens).
    Enquanto esse serviço estiver com problema, o canal é pulado; o aviso sobre o próprio serviço sai pelos
    outros canais e o "Resolvido" sai por todos;
  - canal sem configuração (falta a variável de ambiente) é pulado e aparece como "não configurado".
Uma interface nova é uma subclasse de Notificador com `enviar()` e uma entrada em TIPOS.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import smtplib
import socket
import ssl
import urllib.request
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

from . import caminhos
from .regras import GRAVIDADE
from .util import agora_iso, anexar_linha

log = logging.getLogger("notificadores")
ROTULO_NIVEL = {"info": "INFO", "aviso": "ATENÇÃO", "grave": "GRAVE", "critico": "CRÍTICO", "ok": "RESOLVIDO"}


@dataclass
class Mensagem:
    assunto: str
    texto: str
    nivel: str = "info"                 # info, aviso, grave, critico (no "Resolvido": o nível do incidente)
    servico: str = ""                   # serviço de que a mensagem trata
    origem: str = "vigia"               # quem pediu: o vigia ou o próprio bot
    resolvido: bool = False
    quando: str = field(default_factory=agora_iso)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    maquina: str = field(default_factory=socket.gethostname)

    def corpo(self) -> str:
        return (f"{self.texto}\n\nServiço: {self.servico or '-'}\nOrigem: {self.origem}\nMáquina: {self.maquina}\n"
                f"Quando: {self.quando.replace('T', ' ')}\n\nPara ver tudo: supervisor status (ou o painel local)")


class Notificador(ABC):
    tipo = "?"

    def __init__(self, nome: str | None = None, depende_de: str | None = None, nivel_minimo: str = "info",
                 env: dict | None = None):
        self.nome = nome or self.tipo
        self.depende_de = depende_de or None
        self.nivel_minimo = nivel_minimo if nivel_minimo in GRAVIDADE else "info"
        self.env = os.environ if env is None else env

    def configurado(self) -> tuple[bool, str]:
        """(pronto para enviar?, motivo se não). Nunca devolve valores de segredo."""
        return True, ""

    @abstractmethod
    def enviar(self, msg: Mensagem) -> None:
        """Entrega a mensagem; levanta exceção se falhar."""

    def _faltando(self, *variaveis: str) -> list[str]:
        return [v for v in variaveis if v and not self.env.get(v)]


class LogNotificador(Notificador):
    tipo = "log"

    def __init__(self, nome: str | None = None, arquivo: str = "%SUPERVISOR_RUNTIME%\\alertas.jsonl", **kw):
        super().__init__(nome, **kw)
        self.arquivo = caminhos.caminho_do_inventario(arquivo)

    def enviar(self, msg: Mensagem) -> None:
        anexar_linha(self.arquivo, json.dumps({"quando": msg.quando, "id": msg.id, "nivel": msg.nivel,
                                               "resolvido": msg.resolvido, "servico": msg.servico,
                                               "origem": msg.origem, "assunto": msg.assunto, "texto": msg.texto},
                                              ensure_ascii=False))


class ArquivoNotificador(Notificador):
    tipo = "arquivo"

    def __init__(self, nome: str | None = None, pasta: str = "%SUPERVISOR_RUNTIME%\\caixa_saida", **kw):
        super().__init__(nome, **kw)
        self.pasta = caminhos.caminho_do_inventario(pasta)

    def enviar(self, msg: Mensagem) -> None:
        self.pasta.mkdir(parents=True, exist_ok=True)
        seguro = "".join(c if c.isalnum() or c in "-_" else "_" for c in (msg.servico or "geral"))[:40]
        nome = f"{dt.datetime.now():%Y%m%d_%H%M%S_%f}_{seguro}.txt"
        tmp = self.pasta / (nome + ".tmp")            # quem consome a pasta nunca pega o arquivo pela metade
        tmp.write_text(f"{msg.assunto}\n\n{msg.corpo()}", encoding="utf-8")
        os.replace(tmp, self.pasta / nome)


class EmailNotificador(Notificador):
    tipo = "email"

    def __init__(self, nome: str | None = None, host_env: str = "SUPERVISOR_SMTP_HOST",
                 porta_env: str = "SUPERVISOR_SMTP_PORTA", usuario_env: str = "SUPERVISOR_SMTP_USUARIO",
                 senha_env: str = "SUPERVISOR_SMTP_SENHA", de_env: str = "SUPERVISOR_SMTP_DE",
                 para_env: str = "SUPERVISOR_SMTP_PARA", para: str | None = None, tls: str = "starttls",
                 timeout: float = 20, smtp_factory=None, **kw):
        super().__init__(nome, **kw)
        self.host_env, self.porta_env, self.usuario_env, self.senha_env = host_env, porta_env, usuario_env, senha_env
        self.de_env, self.para_env, self.para = de_env, para_env, para
        self.tls = tls if tls in ("starttls", "ssl", "nenhum") else "starttls"
        self.timeout = timeout
        self.smtp_factory = smtp_factory                # injeção para teste

    def _destino(self) -> str:
        return self.para or self.env.get(self.para_env, "")

    def configurado(self) -> tuple[bool, str]:
        faltando = self._faltando(self.host_env, self.de_env)
        if not self._destino():
            faltando.append(self.para_env)
        if self.env.get(self.usuario_env) and not self.env.get(self.senha_env):
            faltando.append(self.senha_env)
        return (not faltando, f"falta a variável de ambiente {', '.join(faltando)}" if faltando else "")

    def enviar(self, msg: Mensagem) -> None:
        ok, motivo = self.configurado()
        if not ok:
            raise RuntimeError(motivo)
        host = self.env[self.host_env]
        porta = int(self.env.get(self.porta_env) or (465 if self.tls == "ssl" else 587))
        m = EmailMessage()
        m["Subject"], m["From"], m["To"] = msg.assunto, self.env[self.de_env], self._destino()
        m.set_content(msg.corpo())
        if self.smtp_factory:
            cliente = self.smtp_factory(host, porta, self.timeout)
        elif self.tls == "ssl":
            cliente = smtplib.SMTP_SSL(host, porta, timeout=self.timeout, context=ssl.create_default_context())
        else:
            cliente = smtplib.SMTP(host, porta, timeout=self.timeout)
        with cliente as s:
            if self.tls == "starttls":
                s.starttls(context=ssl.create_default_context())
            usuario = self.env.get(self.usuario_env)
            if usuario:
                s.login(usuario, self.env[self.senha_env])
            s.send_message(m)


class WebhookNotificador(Notificador):
    tipo = "webhook"

    def __init__(self, nome: str | None = None, url_env: str = "SUPERVISOR_WEBHOOK_URL", campo_texto: str = "text",
                 extra: dict | None = None, timeout: float = 15, abrir_url=None, **kw):
        super().__init__(nome, **kw)
        self.url_env, self.campo_texto, self.extra, self.timeout = url_env, campo_texto, dict(extra or {}), timeout
        self.abrir_url = abrir_url or urllib.request.urlopen      # injeção para teste

    def configurado(self) -> tuple[bool, str]:
        url = self.env.get(self.url_env, "")
        if not url:
            return False, f"falta a variável de ambiente {self.url_env}"
        if not url.lower().startswith(("https://", "http://")):
            return False, f"{self.url_env} precisa começar com https:// (ou http://)"
        return True, ""

    def montar_corpo(self, msg: Mensagem) -> dict:
        return {**self.extra, self.campo_texto: f"{msg.assunto}\n{msg.texto}", "nivel": msg.nivel,
                "servico": msg.servico, "resolvido": msg.resolvido, "quando": msg.quando}

    def enviar(self, msg: Mensagem) -> None:
        ok, motivo = self.configurado()
        if not ok:
            raise RuntimeError(motivo)
        dados = json.dumps(self.montar_corpo(msg), ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.env[self.url_env], data=dados, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8",
                                              "User-Agent": "service-supervisor"})
        with self.abrir_url(req, timeout=self.timeout) as r:
            status = getattr(r, "status", 200)
            if status >= 300:
                raise RuntimeError(f"webhook respondeu HTTP {status}")


TIPOS: dict[str, type[Notificador]] = {"log": LogNotificador, "arquivo": ArquivoNotificador,
                                       "email": EmailNotificador, "webhook": WebhookNotificador}
CANAIS_PADRAO = [{"tipo": "log", "nome": "registro"}]


def criar_canais(cfg_alertas: dict | None, env: dict | None = None,
                 so_tipos: set[str] | None = None) -> tuple[list[Notificador], list[dict], list[str]]:
    """Inventário -> (canais ativos, descrição dos inativos, avisos). Config ruim vira aviso, nunca exceção.
    `so_tipos` restringe os tipos aceitos (a demonstração usa só os que gravam arquivo)."""
    canais_cfg = (cfg_alertas or {}).get("canais")
    if canais_cfg is None:
        canais_cfg = CANAIS_PADRAO
    ativos: list[Notificador] = []
    inativos: list[dict] = []
    avisos: list[str] = []
    for c in canais_cfg if isinstance(canais_cfg, list) else []:
        if not isinstance(c, dict):
            avisos.append("canal de alerta que não é objeto: ignorado")
            continue
        tipo = c.get("tipo")
        nome = c.get("nome") or tipo
        classe = TIPOS.get(tipo)
        if classe is None:
            avisos.append(f"canal '{nome}': tipo desconhecido '{tipo}'")
            continue
        if c.get("ativo", True) is False or (so_tipos is not None and tipo not in so_tipos):
            motivo = "desativado no inventário" if c.get("ativo", True) is False else "desligado nesta execução"
            inativos.append({"nome": nome, "tipo": tipo, "ativo": False, "configurado": False, "motivo": motivo,
                             "depende_de": c.get("depende_de"), "nivel_minimo": c.get("nivel_minimo", "info")})
            continue
        kw = {k: v for k, v in c.items() if k not in ("tipo", "nome", "ativo") and not k.startswith("_")}
        try:
            ativos.append(classe(nome=nome, env=env, **kw))
        except TypeError as e:
            avisos.append(f"canal '{nome}': campo inválido ({e})")
    return ativos, inativos, avisos


def selecionar(canais: list[Notificador], msg: Mensagem,
               fora: set[str] | frozenset = frozenset()) -> tuple[list[Notificador], list[Notificador]]:
    """(canais que recebem, canais pulados só por dependência). `fora` = serviços com problema agora."""
    fora_ef = set(fora)
    if msg.resolvido:
        fora_ef.discard(msg.servico)                    # voltou: o canal que dependia dele volta junto
    elif GRAVIDADE.get(msg.nivel, 0) >= GRAVIDADE["aviso"] and msg.servico:
        fora_ef.add(msg.servico)                        # o aviso é sobre ele: não confiar no canal que depende dele
    escolhidos, pulados = [], []
    for c in canais:
        if not c.configurado()[0]:
            continue
        if GRAVIDADE.get(msg.nivel, 0) < GRAVIDADE.get(c.nivel_minimo, 0):
            continue
        if c.depende_de and c.depende_de in fora_ef:
            pulados.append(c)
            continue
        escolhidos.append(c)
    return escolhidos, pulados


class Despachante:
    """Envia uma mensagem pelos canais escolhidos e registra cada tentativa em entregas.jsonl (o painel lê)."""

    def __init__(self, canais: list[Notificador], inativos: list[dict] | None = None, avisos: list[str] | None = None,
                 registro: Path | None = None):
        self.canais, self.inativos, self.avisos = canais, list(inativos or []), list(avisos or [])
        self.registro = registro

    @classmethod
    def do_inventario(cls, inv: dict, env: dict | None = None, so_tipos: set[str] | None = None) -> Despachante:
        ativos, inativos, avisos = criar_canais(inv.get("alertas") or {}, env, so_tipos)
        for a in avisos:
            log.warning("alertas: %s", a)
        return cls(ativos, inativos, avisos, registro=caminhos.arquivo_entregas())

    def enviar(self, msg: Mensagem, fora: set[str] | frozenset = frozenset()) -> bool:
        """True se ao menos um canal entregou, ou se nenhum canal devia receber (filtro de nível).
        False se todos falharam ou se os únicos canais possíveis dependem de um serviço fora (tentar depois)."""
        escolhidos, pulados = selecionar(self.canais, msg, fora)
        if not escolhidos:
            return not pulados
        algum = False
        for c in escolhidos:
            try:
                c.enviar(msg)
                ok, erro = True, None
            except Exception as e:  # noqa: BLE001 - um canal com defeito não pode impedir os outros
                ok, erro = False, f"{type(e).__name__}: {e}"[:300]
                log.error("canal %s falhou: %s", c.nome, erro)
            algum = algum or ok
            self._registrar(msg, c, ok, erro)
        return algum

    def _registrar(self, msg: Mensagem, c: Notificador, ok: bool, erro: str | None) -> None:
        if self.registro is None:
            return
        try:
            anexar_linha(self.registro, json.dumps({
                "quando": agora_iso(), "id": msg.id, "origem": msg.origem, "servico": msg.servico,
                "nivel": msg.nivel, "resolvido": msg.resolvido, "assunto": msg.assunto[:160],
                "canal": c.nome, "tipo": c.tipo, "ok": ok, "erro": erro}, ensure_ascii=False))
        except OSError as e:
            log.warning("não consegui registrar a entrega: %s", e)

    def descrever(self) -> list[dict]:
        """Para o status.json e o painel: nome, tipo e se está pronto. Nunca inclui valores de ambiente."""
        out = []
        for c in self.canais:
            ok, motivo = c.configurado()
            out.append({"nome": c.nome, "tipo": c.tipo, "ativo": True, "configurado": ok, "motivo": motivo,
                        "depende_de": c.depende_de, "nivel_minimo": c.nivel_minimo})
        return out + self.inativos
