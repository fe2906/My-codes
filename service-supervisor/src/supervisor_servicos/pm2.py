"""
Conversa com o PM2 pela linha de comando, e um PM2 SIMULADO para testes e demonstração.

Regra principal: **falha ao ler o PM2 nunca vira "PM2 sem processos"**. `processos()` levanta ErroPM2 quando não
consegue a lista. No original, qualquer falha devolvia {} e quem chamava concluía que TODOS os serviços estavam
ausentes: o vigia abria um alerta por serviço e o guardião mandava iniciar todos, o que no PM2 também religa os
que já estavam rodando.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import caminhos
from .processo import Estourou, rodar_processo


class ErroPM2(RuntimeError):
    """Não deu para falar com o PM2 (daemon fora, pm2 não encontrado, saída ilegível, prazo estourado)."""


def caminho_pm2() -> str:
    achado = shutil.which("pm2") or shutil.which("pm2.cmd")
    if achado:
        return achado
    candidato = Path(os.environ.get("APPDATA", "")) / "npm" / "pm2.cmd"
    if candidato.exists():
        return str(candidato)
    raise ErroPM2("pm2 não encontrado no PATH (instale com instalar\\1_instalar_pm2.bat)")


def env_com_node() -> dict[str, str]:
    """PATH com o Node e o npm. Um processo aberto ANTES de instalar o Node (o editor e seus terminais, por exemplo)
    guarda o PATH antigo; sem isto o pm2.cmd falha ('node não é reconhecido')."""
    env = os.environ.copy()
    partes = env.get("PATH", "").split(os.pathsep)
    for extra in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs",
                  Path(os.environ.get("APPDATA", "")) / "npm"):
        if extra.exists() and str(extra) not in partes:
            partes.append(str(extra))
    env["PATH"] = os.pathsep.join(partes)
    return env


def interpretar_jlist(texto: str) -> dict[str, dict]:
    """Saída do 'pm2 jlist' -> {nome: {status, reinicios, inicio_ms, pid, memoria_mb, cpu}}.

    O JSON vem numa linha, mas antes podem vir linhas como "[PM2] Spawning PM2 daemon..." (que também começam com
    '['): procura, de baixo para cima, a última linha que seja uma lista JSON válida. Sem lista: ErroPM2."""
    lista = None
    for linha in reversed((texto or "").splitlines()):
        linha = linha.strip()
        if not linha.startswith("["):
            continue
        try:
            v = json.loads(linha)
        except ValueError:
            continue
        if isinstance(v, list):
            lista = v
            break
    if lista is None:                                     # arquivo do simulador (JSON em várias linhas)
        try:
            v = json.loads(texto or "")
        except ValueError:
            v = None
        if isinstance(v, list):
            lista = v
    if lista is None:
        raise ErroPM2("a saída do 'pm2 jlist' não tem a lista de processos: " + (texto or "").strip()[-200:])
    out: dict[str, dict] = {}
    for p in lista:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        env = p.get("pm2_env") if isinstance(p.get("pm2_env"), dict) else {}
        mon = p.get("monit") if isinstance(p.get("monit"), dict) else {}
        try:
            reinicios = int(env.get("restart_time") or 0)
        except (TypeError, ValueError):
            reinicios = 0
        out[str(p["name"])] = {
            "status": env.get("status"),
            "reinicios": reinicios,
            "inicio_ms": env.get("pm_uptime"),
            "pid": p.get("pid"),
            "memoria_mb": round((mon.get("memory") or 0) / 1048576, 1),
            "cpu": mon.get("cpu"),
        }
    return out


class PM2:
    """PM2 de verdade. Chamadas sem console passam por rodar_processo (prazo + árvore morta no prazo)."""

    simulado = False

    def __init__(self, ecosystem: Path | None = None, pasta_trabalho: Path | None = None):
        self.ecosystem = Path(ecosystem or caminhos.ecosystem())
        self.pasta_trabalho = pasta_trabalho or (caminhos.pasta_runtime() / "tmp")

    def _rodar(self, *args: str, prazo: float = 120) -> tuple[int, str, str]:
        try:
            return rodar_processo([caminho_pm2(), *args], prazo, chave=f"pm2-{args[0]}", env=env_com_node(),
                                  pasta=self.pasta_trabalho)
        except Estourou as e:
            raise ErroPM2(str(e)) from e
        except OSError as e:
            raise ErroPM2(f"não consegui executar o pm2: {e}") from e

    def interativo(self, *args: str, timeout: float | None = None) -> int:
        """Saída direto no console (para a linha de comando)."""
        return subprocess.run([caminho_pm2(), *args], env=env_com_node(), timeout=timeout).returncode

    def processos(self) -> dict[str, dict]:
        codigo, saida, erro = self._rodar("jlist", prazo=60)
        if codigo != 0:
            raise ErroPM2(f"pm2 jlist saiu com código {codigo}: {(erro or saida).strip()[-200:]}")
        return interpretar_jlist(saida)

    def ping(self) -> None:
        """Sobe o daemon do PM2 se ele caiu (só o guardião deve chamar)."""
        codigo, saida, erro = self._rodar("ping", prazo=120)
        if codigo != 0:
            raise ErroPM2(f"pm2 ping saiu com código {codigo}: {(erro or saida).strip()[-200:]}")

    def _acao(self, *args: str, prazo: float = 120) -> tuple[bool, str]:
        try:
            codigo, saida, erro = self._rodar(*args, prazo=prazo)
        except ErroPM2 as e:
            return False, str(e)
        return codigo == 0, (erro or saida).strip()[-300:]

    def reiniciar(self, nome: str) -> tuple[bool, str]:
        return self._acao("restart", nome)

    def iniciar(self, nomes: list[str]) -> tuple[bool, str]:
        """Inicia SÓ os nomes pedidos a partir do ecosystem (--only). Não passe nomes que já estão no PM2: o
        'pm2 start <ecosystem>' religa os apps do arquivo que já estão rodando."""
        return self._acao("start", str(self.ecosystem), "--only", ",".join(nomes), prazo=180)

    def parar(self, nome: str) -> tuple[bool, str]:
        return self._acao("stop", nome)

    def remover(self, nome: str) -> tuple[bool, str]:
        return self._acao("delete", nome)

    def salvar(self) -> tuple[bool, str]:
        return self._acao("save")


class PM2Simulado:
    """Imita o PM2 a partir de um arquivo JSON no formato do 'pm2 jlist'. Não executa NADA.

    Usado nos testes e na demonstração (SUPERVISOR_DEMO): reiniciar, iniciar e parar só editam o arquivo, como
    o PM2 faria com o estado dele. Assim o vigia, o guardião e o painel rodam o mesmo código do modo real."""

    simulado = True

    def __init__(self, arquivo: Path, agora=time.time):
        self.arquivo = Path(arquivo)
        self.agora = agora
        self.chamadas: list[tuple] = []                  # histórico das ações (os testes conferem)

    def _ler(self) -> list[dict]:
        try:
            v = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ErroPM2(f"PM2 simulado ilegível ({self.arquivo.name}): {e}") from e
        if not isinstance(v, list):
            raise ErroPM2("PM2 simulado: o arquivo precisa ser uma lista")
        return v

    def _gravar(self, lista: list[dict]) -> None:
        from .util import gravar_json_atomico
        gravar_json_atomico(self.arquivo, lista, indent=1)

    def interativo(self, *args: str, timeout: float | None = None) -> int:
        print(f"[PM2 simulado] pm2 {' '.join(args)} (nada foi executado)")
        return 0

    def processos(self) -> dict[str, dict]:
        try:
            texto = self.arquivo.read_text(encoding="utf-8")
        except OSError as e:
            raise ErroPM2(f"PM2 simulado sem arquivo: {e}") from e
        return interpretar_jlist(texto)

    def ping(self) -> None:
        if not self.arquivo.exists():
            self._gravar([])

    def _proc(self, lista: list[dict], nome: str) -> dict | None:
        return next((p for p in lista if p.get("name") == nome), None)

    def reiniciar(self, nome: str) -> tuple[bool, str]:
        self.chamadas.append(("reiniciar", nome))
        lista = self._ler()
        p = self._proc(lista, nome)
        if p is None:
            return False, f"processo {nome} não encontrado"
        env = p.setdefault("pm2_env", {})
        env.update(status="online", pm_uptime=int(self.agora() * 1000), restart_time=int(env.get("restart_time") or 0) + 1)
        self._gravar(lista)
        return True, "ok"

    def iniciar(self, nomes: list[str]) -> tuple[bool, str]:
        self.chamadas.append(("iniciar", tuple(nomes)))
        lista = self._ler()
        for nome in nomes:
            p = self._proc(lista, nome)
            if p is None:
                lista.append({"name": nome, "pid": 40000 + len(lista), "monit": {"memory": 40 * 1048576, "cpu": 0},
                              "pm2_env": {"status": "online", "pm_uptime": int(self.agora() * 1000), "restart_time": 0}})
            else:                                        # o 'pm2 start <ecosystem>' religa quem já está rodando
                env = p.setdefault("pm2_env", {})
                env.update(status="online", pm_uptime=int(self.agora() * 1000),
                           restart_time=int(env.get("restart_time") or 0) + 1)
        self._gravar(lista)
        return True, "ok"

    def parar(self, nome: str) -> tuple[bool, str]:
        self.chamadas.append(("parar", nome))
        lista = self._ler()
        p = self._proc(lista, nome)
        if p is None:
            return False, f"processo {nome} não encontrado"
        p.setdefault("pm2_env", {})["status"] = "stopped"
        self._gravar(lista)
        return True, "ok"

    def remover(self, nome: str) -> tuple[bool, str]:
        self.chamadas.append(("remover", nome))
        lista = [p for p in self._ler() if p.get("name") != nome]
        self._gravar(lista)
        return True, "ok"

    def salvar(self) -> tuple[bool, str]:
        self.chamadas.append(("salvar",))
        return True, "ok"


def criar_pm2() -> PM2 | PM2Simulado:
    """PM2 real, ou o simulado quando SUPERVISOR_DEMO aponta uma pasta (nada é executado)."""
    demo = caminhos.pasta_demo()
    if demo is not None:
        return PM2Simulado(demo / "pm2_jlist.json")
    return PM2()
