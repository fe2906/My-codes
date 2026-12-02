from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ / "src") not in sys.path:
    sys.path.insert(0, str(RAIZ / "src"))

from supervisor_servicos.pm2 import PM2Simulado  # noqa: E402

VARIAVEIS = ("SUPERVISOR_RUNTIME", "SUPERVISOR_DEMO", "SUPERVISOR_SERVICO", "SUPERVISOR_INVENTARIO",
             "SUPERVISOR_PAINEL_CONFIG", "SUPERVISOR_PAINEL_PORTA", "SUPERVISOR_SMTP_HOST", "SUPERVISOR_WEBHOOK_URL")


@pytest.fixture(autouse=True)
def runtime(tmp_path, monkeypatch) -> Path:
    """Cada teste com um runtime próprio e sem herdar configuração da máquina."""
    for v in VARIAVEIS:
        monkeypatch.delenv(v, raising=False)
    pasta = tmp_path / "runtime"
    monkeypatch.setenv("SUPERVISOR_RUNTIME", str(pasta))
    return pasta


class Relogio:
    def __init__(self, t: float | None = None):
        self.t = time.time() if t is None else t

    def __call__(self) -> float:
        return self.t

    def avancar(self, seg: float) -> None:
        self.t += seg


@pytest.fixture
def relogio() -> Relogio:
    return Relogio()


def proc(nome: str, status: str = "online", inicio: float | None = None, reinicios: int = 0) -> dict:
    return {"name": nome, "pid": 100, "monit": {"memory": 10 * 1048576, "cpu": 0},
            "pm2_env": {"status": status, "pm_uptime": int((inicio or time.time() - 3600) * 1000),
                        "restart_time": reinicios}}


@pytest.fixture
def pm2_sim(tmp_path, relogio):
    def criar(processos: list[dict]) -> PM2Simulado:
        arq = tmp_path / "pm2" / "pm2_jlist.json"
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(json.dumps(processos), encoding="utf-8")
        return PM2Simulado(arq, agora=relogio)
    return criar


@pytest.fixture
def inventario_arq(tmp_path):
    """Grava um inventário e devolve o caminho (os scripts citados são criados na pasta)."""
    def gravar(servicos: list[dict], alertas: dict | None = None, arq: Path | None = None) -> Path:
        pasta = tmp_path / "bots"
        pasta.mkdir(exist_ok=True)
        for s in servicos:
            if s.get("script"):
                (pasta / s["script"]).write_text("print('oi')\n", encoding="utf-8")
            s.setdefault("pasta", str(pasta))
        arq = arq or tmp_path / "servicos.json"
        arq.write_text(json.dumps({"python_padrao": sys.executable, "alertas": alertas or {}, "servicos": servicos}),
                       encoding="utf-8")
        return arq
    return gravar
