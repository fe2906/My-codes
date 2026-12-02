"""Localiza o Rscript e roda o núcleo R (R/calcular_risco.R)."""
from __future__ import annotations

import glob
import logging
import os
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)
# pasta do projeto (onde fica R/); abspath em vez de resolve() para não trocar drive mapeado por caminho de rede
RAIZ_PROJETO = Path(os.path.abspath(__file__)).parents[2]


def localizar_rscript() -> str | None:
    """Ordem: variável RSCRIPT, PATH, instalações padrão no Windows (versão mais nova)."""
    env = os.environ.get("RSCRIPT")
    if env and Path(env).exists():
        return env
    no_path = shutil.which("Rscript")
    if no_path:
        return no_path
    padroes = []
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
        if base:
            padroes += glob.glob(os.path.join(base, "Programs", "R", "R-*", "bin", "Rscript.exe"))
            padroes += glob.glob(os.path.join(base, "R", "R-*", "bin", "Rscript.exe"))
    if padroes:
        def versao(p: str) -> tuple:
            nome = Path(p).parent.parent.name.removeprefix("R-")
            return tuple(int(x) if x.isdigit() else 0 for x in nome.split("."))
        return sorted(set(padroes), key=versao)[-1]
    return None


def rodar_nucleo(raiz: Path, arquivo_config: Path, pasta_saida: Path, rscript: str | None = None) -> Path:
    rscript = rscript or localizar_rscript()
    if not rscript:
        raise FileNotFoundError("Rscript não encontrado: instale o R (só base R é necessário) ou defina RSCRIPT")
    cmd = [rscript, "--vanilla", str(raiz / "R" / "calcular_risco.R"), str(arquivo_config), str(pasta_saida)]
    log.info("rodando núcleo R: Rscript calcular_risco.R %s -> %s", Path(arquivo_config).name, Path(pasta_saida).name)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    for linha in (proc.stdout or "").splitlines():
        log.info("  [R] %s", linha.split("] ", 1)[-1] if "] " in linha else linha)
    if proc.returncode != 0:
        raise RuntimeError(f"núcleo R falhou (código {proc.returncode}): {(proc.stderr or proc.stdout)[-2000:]}")
    return pasta_saida
