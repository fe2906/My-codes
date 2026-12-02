"""
Painel dos Serviços: página local, SÓ LEITURA, com o estado dos serviços, batimentos, incidentes, canais de
alerta, tarefas agendadas, consumo de API e a linha do tempo.

    python -m supervisor_servicos.painel             # servidor em http://127.0.0.1:8765 (o PM2 roda assim)
    python -m supervisor_servicos.painel --uma-vez   # coleta tudo 1x e imprime o JSON (teste)

Desenho:
  - só lê: não há rota que religue, pare ou escreva nos bots. Sem botões = nenhum site aberto no navegador
    consegue mandar comando para cá. Para agir: supervisor.bat;
  - ouve só em 127.0.0.1 e confere o cabeçalho Host (protege contra DNS rebinding); CSP, nosniff, X-Frame-Options;
  - cada fonte tem sua thread; programas externos rodam com prazo, sem pipe e com a árvore morta no prazo;
  - o que pode morar num drive de rede é lido por um processo filho (coletor_isolado.py);
  - dado velho nunca aparece como atual (montagem.py);
  - o batimento para o vigia só é gravado quando o próprio servidor responde /saude (que confere as coletas e
    monta o status): servidor travado ou coleta presa -> sem batimento -> o vigia religa;
  - grava 1 amostra por minuto do nível de cada serviço (8 dias) para a matriz de 24 h;
  - coleta mais rápido quando alguém está com a página aberta e devagar quando ninguém está olhando.
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import logging
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import cliente
from . import coletas
from .contexto import Contexto, criar_contexto
from .montagem import calcular_servicos, montar, pm2_fresco

log = logging.getLogger("painel")

COLETAS = [  # (seção, função, intervalo com a página aberta, intervalo sem ninguém olhando) em segundos
    ("pm2", coletas.coletar_pm2, 15, 60),
    ("local", coletas.coletar_local, 5, 30),
    ("infra", coletas.coletar_infra, 30, 120),
    ("windows", coletas.coletar_windows, 60, 300),
    ("arquivos", coletas.coletar_arquivos, 60, 300),
    ("uso", coletas.coletar_uso, 120, 600),
]
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def laco_de_coleta(ctx: Contexto, secao: str, funcao, olhando_seg: float, ocioso_seg: float) -> None:
    """Uma thread por fonte: uma fonte lenta (PowerShell, drive de rede) nunca atrasa as outras."""
    E = ctx.estado
    E.intervalo[secao] = ocioso_seg

    def laco():
        ultimo_log = ("", 0.0)
        while True:
            t0 = time.time()
            try:
                E.por(secao, funcao(ctx))
            except Exception as e:  # noqa: BLE001 - registra e segue; a página mostra o erro na seção
                texto = f"{type(e).__name__}: {e}"
                E.erro(secao, texto)
                if texto != ultimo_log[0] or time.time() - ultimo_log[1] > 600:
                    log.warning("coleta %s falhou: %s", secao, texto[:300])
                    ultimo_log = (texto, time.time())
            olhando = E.olhando()
            E.intervalo[secao] = olhando_seg if olhando else ocioso_seg
            fim = t0 + E.intervalo[secao]
            while time.time() < fim:
                time.sleep(1)
                if not olhando and E.olhando():      # alguém abriu a página: atualiza já
                    break

    threading.Thread(target=laco, name=f"coleta-{secao}", daemon=True).start()


def amostrador(ctx: Contexto) -> None:
    """Uma amostra por minuto do nível de cada serviço (sem PM2 fresco, o minuto fica 'sem dado')."""
    while True:
        time.sleep(61 - time.time() % 60)
        try:
            dados, quando, _ = ctx.estado.foto()
            if not pm2_fresco(ctx, quando):
                continue
            agora = dt.datetime.now()
            ctx.hist.marcar(agora, {s["nome"]: s["nivel"] for s in calcular_servicos(ctx, dados, quando, agora, False)})
        except Exception:  # noqa: BLE001
            log.exception("amostrador do histórico falhou")


def batimento_painel(ctx: Contexto) -> None:
    """Bate para o vigia SÓ se a página responde de verdade (pede /saude ao próprio servidor)."""
    ultimo_log = 0.0
    time.sleep(5)
    while True:
        motivo = None
        try:
            con = http.client.HTTPConnection("127.0.0.1", ctx.porta, timeout=15)
            try:
                con.request("GET", "/saude", headers={"Host": f"127.0.0.1:{ctx.porta}"})
                r = con.getresponse()
                corpo = r.read(300).decode("utf-8", "replace")
            finally:
                con.close()
            if r.status == 200:
                _, _, erros = ctx.estado.foto()
                pm2_ruim = "pm2" in erros and time.time() - erros["pm2"][0] > 120
                cliente.batimento("degradado" if pm2_ruim else "ok", servico=ctx.nome, minimo_seg=20)
            elif r.status == 500:                       # religar não conserta: aparece como degradado
                cliente.batimento("degradado", servico=ctx.nome, minimo_seg=20, motivo=corpo[:120])
            else:
                motivo = f"/saude respondeu {r.status}: {corpo[:160]}"
        except Exception as e:  # noqa: BLE001
            motivo = f"/saude sem resposta: {type(e).__name__}: {e}"
        if motivo and time.time() - ultimo_log > 300:
            log.warning("sem batimento (%s); se durar mais de 5 min o vigia religa o painel", motivo)
            ultimo_log = time.time()
        time.sleep(30)


class Pedido(BaseHTTPRequestHandler):
    server_version = "PainelServicos/1.0"
    timeout = 10                                 # conexão aberta sem pedido não prende uma thread para sempre

    def log_message(self, *args) -> None:       # sem uma linha de log por pedido
        pass

    @property
    def ctx(self) -> Contexto:
        return self.server.ctx  # type: ignore[attr-defined]

    def _enviar(self, codigo: int, corpo: bytes, tipo: str = "text/plain; charset=utf-8") -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if tipo.startswith("text/html"):
            self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        try:
            self.wfile.write(corpo)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self) -> None:  # noqa: N802 - nome exigido pelo http.server
        ctx = self.ctx
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"127.0.0.1:{ctx.porta}", f"localhost:{ctx.porta}"):
            return self._enviar(403, b"host nao permitido")
        caminho, _, consulta = self.path.partition("?")
        if caminho in ("/", "/index.html"):
            ctx.estado.ultimo_acesso = time.time()
            return self._enviar(200, ctx.ler_pagina(), "text/html; charset=utf-8")
        if caminho == "/api/status":
            # "?fundo=1" = página escondida, só atualiza título e ícone: não conta como alguém olhando
            if "fundo=1" not in consulta.split("&"):
                ctx.estado.ultimo_acesso = time.time()
            try:
                corpo = json.dumps(montar(ctx), ensure_ascii=False, default=str).encode("utf-8")
            except Exception as e:  # noqa: BLE001
                log.exception("erro montando o status")
                corpo = json.dumps({"erro_painel": f"{type(e).__name__}: {e}"}).encode("utf-8")
                return self._enviar(500, corpo, "application/json; charset=utf-8")
            return self._enviar(200, corpo, "application/json; charset=utf-8")
        if caminho == "/vivo":                   # leve: o .bat de abrir usa
            return self._enviar(200, b"ok")
        if caminho == "/saude":                  # o batimento usa: coletas andando e status montando
            parados = ctx.estado.parados()
            if parados:
                return self._enviar(503, ("coleta parada: " + ", ".join(parados)).encode("utf-8"))
            try:
                montar(ctx)
            except Exception as e:  # noqa: BLE001
                return self._enviar(500, f"status quebrado: {type(e).__name__}: {e}"[:300].encode("utf-8"))
            return self._enviar(200, b"ok")
        return self._enviar(404, b"nao encontrado")


class Servidor(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False                 # no Windows, reuse deixaria 2 painéis na mesma porta

    def __init__(self, endereco, handler, ctx: Contexto):
        self.ctx = ctx
        self.vagas = threading.BoundedSemaphore(32)  # teto de conexões simultâneas (é local; 32 é de sobra)
        super().__init__(endereco, handler)

    def server_bind(self) -> None:
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address) -> None:
        if not self.vagas.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.vagas.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.vagas.release()


def criar_servidor(ctx: Contexto, tentativas: int = 16) -> Servidor | None:
    for tentativa in range(tentativas):          # religamento rápido: a porta pode demorar a soltar
        try:
            return Servidor(("127.0.0.1", ctx.porta), Pedido, ctx)
        except OSError as e:
            if tentativa == 0:
                log.warning("porta %s ocupada (%s); tento de novo por até %s s", ctx.porta, e, 2 * tentativas)
            time.sleep(2)
    return None


def iniciar_threads(ctx: Contexto) -> None:
    for secao, funcao, olhando, ocioso in COLETAS:
        laco_de_coleta(ctx, secao, funcao, olhando, ocioso)
    threading.Thread(target=amostrador, args=(ctx,), name="historico", daemon=True).start()
    if ctx.nome:
        threading.Thread(target=batimento_painel, args=(ctx,), name="batimento", daemon=True).start()


def coletar_uma_vez(ctx: Contexto) -> dict:
    for secao, funcao, *_ in COLETAS:
        try:
            ctx.estado.por(secao, funcao(ctx))
        except Exception as e:  # noqa: BLE001
            ctx.estado.erro(secao, f"{type(e).__name__}: {e}")
    return montar(ctx)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s | painel | %(levelname)s | %(message)s")
    ctx = criar_contexto()
    (ctx.runtime / "painel").mkdir(parents=True, exist_ok=True)
    os.chdir(ctx.runtime / "painel")            # pasta de trabalho local: o projeto pode morar num drive de rede
    if "--uma-vez" in argv:
        print(json.dumps(coletar_uma_vez(ctx), ensure_ascii=False, indent=1, default=str))
        return 0
    servidor = criar_servidor(ctx)
    if servidor is None:
        log.error("porta %s continua ocupada: já existe outro painel rodando? (netstat -ano | findstr %s)", ctx.porta, ctx.porta)
        return 1
    iniciar_threads(ctx)
    log.info("Painel em http://127.0.0.1:%s (só leitura)%s", ctx.porta, " · PM2 SIMULADO" if ctx.demo else "")
    try:
        servidor.serve_forever(poll_interval=1)
    finally:
        ctx.hist.salvar()
    return 0
