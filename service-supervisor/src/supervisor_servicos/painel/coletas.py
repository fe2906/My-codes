"""
Coletas do painel. Cada uma roda na sua thread (servidor.py) e só LÊ:

| Seção      | Fonte                                                                                    |
|------------|------------------------------------------------------------------------------------------|
| pm2        | `pm2 jlist` (só se o daemon já existe: o painel nunca ressuscita o PM2)                  |
| local      | batimentos, status.json e estado do vigia, vigia.log, guardiao.log, entregas.jsonl       |
| infra      | sondas de pasta (drive de rede) e de porta TCP, cada uma numa thread com prazo           |
| windows    | tarefas de uma pasta do Agendador e adaptadores de VPN (PowerShell, com prazo)           |
| arquivos   | o que pode morar num drive de rede (inventário, arquivos de estado dos bots): processo   |
|            | FILHO com prazo, para a queda do drive travar o filho e nunca o servidor                 |
| uso        | consumo de API registrado pelos bots (uso_api.py)                                        |
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import socket
import sys
import threading
import time
from functools import partial
from pathlib import Path

from .. import caminhos
from ..pm2 import PM2Simulado, caminho_pm2, env_com_node, interpretar_jlist
from ..processo import Estourou, rodar_processo
from ..util import cauda, iso, ler_json_obj
from . import tarefas as T
from .contexto import PASTA_PAINEL, Contexto

RE_VIGIA = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:,\d+)? \| vigia \| (\w+) \| (.*)$")
RE_ALERTA = re.compile(r"^ALERTA \[(\w+)\] (.*)$")
RE_GUARDIAO = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)$")
SECOES_ARQUIVOS = ("inventario", "estados")


# ---- PM2 --------------------------------------------------------------------------------------------
def _processo_e(pid: int, exe: str) -> bool:
    """O pid existe, está vivo e é mesmo `exe` (protege contra pid reaproveitado). Só Windows."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(0x1000, False, pid)                       # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        codigo = wintypes.DWORD()
        if not k32.GetExitCodeProcess(h, ctypes.byref(codigo)) or codigo.value != 259:   # 259 = STILL_ACTIVE
            return False
        buf = ctypes.create_unicode_buffer(1024)
        tam = wintypes.DWORD(len(buf))
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(tam)):
            return True                                              # vivo; só não deu para ler o nome
        return os.path.basename(buf.value).lower() == exe.lower()
    finally:
        k32.CloseHandle(h)


def pm2_daemon_vivo() -> bool:
    """O 'pm2 jlist' SOBE um daemon vazio se ele estiver parado. O painel é só leitura e nunca faz isso (quem
    religa o PM2 é o guardião): antes de perguntar, confere pelo pm2.pid se o daemon existe."""
    if os.name != "nt":
        return True
    home = Path(os.environ.get("PM2_HOME") or Path(os.environ.get("USERPROFILE") or Path.home()) / ".pm2")
    try:
        pid = int((home / "pm2.pid").read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return False
    return _processo_e(pid, "node.exe")


def coletar_pm2(ctx: Contexto) -> dict:
    if ctx.demo is not None:
        return PM2Simulado(ctx.demo / "pm2_jlist.json").processos()
    if not pm2_daemon_vivo():
        raise RuntimeError("o daemon do PM2 não está rodando (o guardião religa em até 10 min)")
    codigo, saida, erro = rodar_processo([caminho_pm2(), "jlist"], 45, "painel-pm2", env=env_com_node(),
                                         pasta=ctx.runtime / "painel")
    if codigo != 0:
        raise RuntimeError(f"pm2 jlist falhou (código {codigo}): {(erro or saida)[-200:].strip()}")
    return interpretar_jlist(saida)


# ---- disco local ------------------------------------------------------------------------------------
def eventos_logs(runtime: Path, horas: int = 72) -> list[dict]:
    """Alertas e erros do vigia e as ações do guardião, a partir dos logs (o nível vem escrito: ALERTA [nivel])."""
    desde = dt.datetime.now() - dt.timedelta(hours=horas)
    out = []
    for linha in cauda(runtime / "vigia.log"):
        m = RE_VIGIA.match(linha)
        if not m:
            continue
        quando = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        if quando < desde:
            continue
        nivel_log, msg = m.group(2), m.group(3).strip()
        a = RE_ALERTA.match(msg)
        if a:
            nivel = a.group(1) if a.group(1) in ("ok", "info", "aviso", "grave", "critico") else "aviso"
            out.append({"quando": iso(quando), "nivel": nivel, "texto": a.group(2).strip(), "origem": "Vigia"})
        elif msg.startswith("ENCERRADO"):
            out.append({"quando": iso(quando), "nivel": "info", "texto": "Incidente encerrado: " + msg[10:].strip()[:180],
                        "origem": "Vigia"})
        elif nivel_log == "ERROR":
            out.append({"quando": iso(quando), "nivel": "grave", "texto": f"Vigia: {msg[:160]}", "origem": "Vigia"})
    for linha in cauda(runtime / "guardiao.log", 50_000):
        m = RE_GUARDIAO.match(linha)
        if not m:
            continue
        quando = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        if quando < desde:
            continue
        msg = m.group(2).strip()
        if msg.startswith("ERRO"):
            out.append({"quando": iso(quando), "nivel": "grave", "origem": "Guardião",
                        "texto": "Guardião: " + msg[5:].strip()[:160]})
        elif msg.startswith("iniciados:"):
            out.append({"quando": iso(quando), "nivel": "aviso", "origem": "Guardião",
                        "texto": "Guardião iniciou o que faltava no PM2: " + msg[10:].strip()})
        else:
            out.append({"quando": iso(quando), "nivel": "aviso", "origem": "Guardião", "texto": f"Guardião: {msg[:160]}"})
    return out


def ler_entregas(arq: Path, dias: int = 2) -> list[dict]:
    """Tentativas de entrega dos últimos dias (uma linha por canal por mensagem)."""
    corte = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
    out = []
    for linha in cauda(arq, 400_000):
        try:
            e = json.loads(linha)
        except ValueError:
            continue
        if isinstance(e, dict) and str(e.get("quando") or "") >= corte and e.get("canal"):
            out.append({k: e.get(k) for k in ("quando", "id", "origem", "servico", "nivel", "resolvido", "assunto",
                                              "canal", "tipo", "ok", "erro")})
    return out


def coletar_local(ctx: Contexto) -> dict:
    """Tudo em disco local: barato."""
    batimentos = {}
    pasta = ctx.runtime / "batimentos"
    if pasta.is_dir():
        for arq in pasta.glob("*.json"):
            d = ler_json_obj(arq)
            if d is None:
                continue
            try:
                batimentos[str(d.get("servico") or arq.stem)] = {
                    "estado": d.get("estado"), "ts": float(d.get("ts") or 0),
                    "info": d.get("info") if isinstance(d.get("info"), dict) else {}}
            except (TypeError, ValueError):
                continue
    vigia: dict = {}
    st = ler_json_obj(ctx.runtime / "status.json")
    if st:
        vigia["atualizado"] = st.get("atualizado")
        vigia["incidentes"] = [i for i in st.get("incidentes") or [] if isinstance(i, dict)]
        vigia["linhas"] = {s.get("servico"): s for s in st.get("servicos") or [] if isinstance(s, dict)}
        vigia["canais"] = [c for c in st.get("canais") or [] if isinstance(c, dict)]
        vigia["pm2_ok"] = st.get("pm2_ok")
    est = ler_json_obj(ctx.runtime / "estado_vigia.json")
    if est:
        rein = est.get("reinicios") if isinstance(est.get("reinicios"), dict) else {}
        vigia["reinicios"] = {k: [t for t in v if isinstance(t, (int, float))] for k, v in rein.items() if isinstance(v, list)}
        vigia["ultimo_resumo"] = est.get("ultimo_resumo")
    return {"batimentos": batimentos, "vigia": vigia, "eventos": eventos_logs(ctx.runtime),
            "entregas": ler_entregas(ctx.runtime / "entregas.jsonl")}


# ---- sondas de infraestrutura -----------------------------------------------------------------------
class Sonda:
    """Uma medição por vez, numa thread com prazo: os.path.isdir num drive de rede caído ou um DNS fora do ar
    podem travar por minutos. Se a medição anterior ainda estiver presa, não abre outra."""

    def __init__(self):
        self.thread: threading.Thread | None = None
        self.inicio = 0.0
        self.resultado: dict | None = None

    def iniciar(self, funcao) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.resultado, self.inicio = None, time.time()

        def alvo():
            try:
                self.resultado = funcao()
            except Exception as e:  # noqa: BLE001
                self.resultado = {"ok": False, "erro": f"{type(e).__name__}: {e}"[:120]}

        self.thread = threading.Thread(target=alvo, name="sonda", daemon=True)
        self.thread.start()

    def ler(self, ate: float) -> dict:
        if self.thread:
            self.thread.join(max(0.0, ate - time.time()))
        if self.thread and self.thread.is_alive():
            return {"ok": False, "travado_s": round(time.time() - self.inicio)}
        return self.resultado or {"ok": False, "erro": "sem resultado"}


SONDAS: dict[str, Sonda] = {}


def medir_pasta(caminho: str) -> dict:
    t0 = time.perf_counter()
    ok = os.path.isdir(caminho)
    return {"ok": ok, "ms": round((time.perf_counter() - t0) * 1000), **({} if ok else {"erro": "pasta não encontrada"})}


def medir_tcp(host: str, porta: int, prazo: float = 3.0) -> dict:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, porta), timeout=prazo):
            pass
        return {"ok": True, "ms": round((time.perf_counter() - t0) * 1000)}
    except OSError as e:
        return {"ok": False, "erro": str(e)[:120]}


def coletar_infra(ctx: Contexto) -> list[dict]:
    itens = [c for c in ctx.cfg.get("infra") or [] if isinstance(c, dict) and c.get("id")]
    for c in itens:                                   # todas em paralelo, cada uma com sua thread
        if c.get("caminho"):
            f = partial(medir_pasta, str(caminhos.caminho_do_inventario(c["caminho"])))
        else:
            f = partial(medir_tcp, str(c.get("host")), int(c.get("porta") or 0))
        SONDAS.setdefault(c["id"], Sonda()).iniciar(f)
    ate = time.time() + 4.5
    return [{**{k: c.get(k) for k in ("id", "titulo", "falha", "nivel_falha")}, **SONDAS[c["id"]].ler(ate)}
            for c in itens]


# ---- Agendador do Windows -----------------------------------------------------------------------------
def coletar_windows(ctx: Contexto) -> dict:
    if ctx.demo is not None:
        d = ler_json_obj(ctx.demo / "tarefas.json") or {}
        return {"tarefas": T.lista(d.get("tarefas")), "vpn": T.lista(d.get("vpn")), "erro_vpn": None}
    vpn_cfg = ctx.cfg.get("vpn") if isinstance(ctx.cfg.get("vpn"), dict) else {}
    script = T.montar_script(ctx.cfg.get("tarefas_pasta") or "\\", vpn_cfg.get("padrao"))
    codigo, saida, erro = rodar_processo(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode("ascii")], 40, "painel-powershell",
        pasta=ctx.runtime / "painel")
    d = None
    for linha in reversed(saida.splitlines()):
        if linha.strip().startswith("{"):
            try:
                d = json.loads(linha.strip())
            except ValueError:
                continue
            break
    if not isinstance(d, dict):
        raise RuntimeError(f"PowerShell não devolveu JSON (código {codigo}): {erro[:200].strip()}")
    if d.get("erro"):
        raise RuntimeError(str(d["erro"])[:300])
    tarefas = [t for t in T.lista(d.get("tarefas")) if isinstance(t, dict)]
    for t in tarefas:
        t["gatilhos"] = [g for g in T.lista(t.get("gatilhos")) if isinstance(g, dict)]
    vpn = None if d.get("erro_vpn") or not vpn_cfg.get("padrao") else T.lista(d.get("vpn"))
    return {"tarefas": tarefas, "vpn": vpn, "erro_vpn": d.get("erro_vpn")}


# ---- arquivos que podem morar num drive de rede (processo filho) ------------------------------------------
def coletar_arquivos(ctx: Contexto) -> dict:
    """Roda o coletor_isolado.py (uma linha JSON por seção). Seção que falha ou não chega a tempo mantém o último
    dado bom e fica marcada com erro; se nada chegar, a seção inteira falha."""
    anterior = ctx.estado.foto()[0].get("arquivos") or {}
    novo = {k: anterior.get(k) for k in SECOES_ARQUIVOS}
    estourou, codigo, err = None, None, ""
    cfg_painel = caminhos.arquivo_config_painel()
    cmd = [sys.executable, "-X", "utf8", str(PASTA_PAINEL / "coletor_isolado.py"), "--inventario", str(ctx.inventario),
           "--config", str(cfg_painel), "--runtime", str(ctx.runtime), "--raiz", str(caminhos.RAIZ_PROJETO)]
    try:
        codigo, saida, err = rodar_processo(cmd, 45, "painel-arquivos", pasta=ctx.runtime / "painel")
    except Estourou as e:
        estourou, saida = str(e), e.parcial
    erros, ms, chegaram = {}, {}, set()
    for linha in saida.splitlines():
        try:
            item = json.loads(linha)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("secao") not in SECOES_ARQUIVOS:
            continue
        s = item["secao"]
        chegaram.add(s)
        ms[s] = item.get("ms")
        if item.get("erro"):
            erros[s] = str(item["erro"])
        else:
            novo[s] = item.get("dados")
    if not chegaram:
        raise RuntimeError(estourou or f"coletor_isolado.py saiu com código {codigo} sem resultado: {err[-300:].strip()}")
    for s in SECOES_ARQUIVOS:
        if s not in chegaram:
            erros[s] = estourou or f"coletor_isolado.py não devolveu esta parte (código {codigo})"
    novo["erros"], novo["duracao_ms"] = erros, ms
    return novo


def coletar_uso(ctx: Contexto) -> dict:
    return ctx.uso.coletar()
