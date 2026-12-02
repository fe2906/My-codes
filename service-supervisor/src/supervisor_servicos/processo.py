"""
Programas externos (pm2, PowerShell, o coletor isolado do painel) com prazo de verdade.

O subprocess.run(timeout=...) não basta no Windows: se um NETO herda o pipe de saída (o node.exe aberto pelo
pm2.cmd) ou um filho fica preso em I/O de um drive de rede, o run() espera para sempre depois do timeout. Aqui:
  - a saída vai para arquivos temporários LOCAIS (sem pipe);
  - a pasta de trabalho é local (abrir um processo com a pasta num drive de rede travado pode travar);
  - no prazo, a árvore inteira é morta (taskkill /T); se nem assim morrer, o processo é abandonado e levanta
    Estourou;
  - enquanto o abandonado da mesma `chave` existir, não abre outro: numa queda longa do drive de rede não se
    acumulam dezenas de processos presos.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from pathlib import Path

SEM_JANELA = 0x08000000 if os.name == "nt" else 0       # CREATE_NO_WINDOW: sem console piscando

PRESOS: dict[str, subprocess.Popen] = {}                 # chave -> processo abandonado que ainda não morreu
_TRAVA = threading.Lock()


class Estourou(RuntimeError):
    """O programa passou do prazo. `parcial` traz o que ele chegou a escrever."""

    def __init__(self, msg: str, parcial: str = ""):
        super().__init__(msg)
        self.parcial = parcial


def _matar_arvore(p: subprocess.Popen) -> None:
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=SEM_JANELA, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            p.kill()
        except OSError:
            pass


def rodar_processo(cmd: list[str], prazo: float, chave: str, env: dict | None = None,
                   pasta: Path | None = None) -> tuple[int, str, str]:
    """Roda `cmd` e devolve (código, saída, erro), sem nunca ficar preso além de ~prazo + 20 s."""
    with _TRAVA:
        preso = PRESOS.get(chave)
        if preso is not None:
            if preso.poll() is None:
                raise Estourou(f"{chave}: a execução anterior ainda está presa (pid {preso.pid}); não abro outra")
            del PRESOS[chave]
    pasta = Path(pasta or tempfile.gettempdir())
    pasta.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=pasta) as saida, tempfile.TemporaryFile(dir=pasta) as erro:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=saida, stderr=erro, cwd=str(pasta), env=env,
                             creationflags=SEM_JANELA)
        try:
            p.wait(timeout=prazo)
        except subprocess.TimeoutExpired:
            _matar_arvore(p)
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            saida.seek(0)
            parcial = saida.read().decode("utf-8-sig", errors="replace")
            morreu = p.poll() is not None
            if not morreu:
                with _TRAVA:
                    PRESOS[chave] = p
            raise Estourou(f"{Path(cmd[0]).name} passou de {prazo:.0f} s"
                           + ("" if morreu else " e não morreu (abandonado)"), parcial) from None
        saida.seek(0)
        erro.seek(0)
        return (p.returncode, saida.read().decode("utf-8-sig", errors="replace"),
                erro.read().decode("utf-8", errors="replace"))
