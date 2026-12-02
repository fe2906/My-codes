"""Feature flag global de ambiente de execução: PAPER vs LIVE.

Princípios (briefing — Camada 6):
- Default sempre PAPER ao iniciar.
- Mudança para LIVE exige TRADING_ENV=LIVE + confirmação interativa no terminal.
- Toda transição é registrada em log de auditoria com timestamp e usuário.
- O EMSXExecutor NÃO é importado neste módulo. A responsabilidade do import
  condicional fica no OrderRouter, garantindo que código LIVE não é carregado
  acidentalmente quando o ambiente é PAPER.
"""
from __future__ import annotations

import getpass
import os
import sys
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path


class ExecutionEnvironment(str, Enum):
    PAPER = "paper"
    LIVE = "live"


_TRADING_ENV_VAR = "TRADING_ENV"
_LIVE_CONFIRMATION_PHRASE = "ATIVAR LIVE"
_AUDIT_LOG_PATH = Path(__file__).resolve().parents[1] / "logs" / "environment_audit.log"


def _audit(message: str) -> None:
    _AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).isoformat()
    try:
        user = getpass.getuser()
    except Exception:
        user = "unknown"
    with _AUDIT_LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(f"{timestamp}\t{user}\t{message}\n")


def _confirm_live_interactive() -> bool:
    # stdin sem TTY (CI, container, serviço) nunca pode ativar LIVE silenciosamente.
    if not sys.stdin.isatty():
        _audit("LIVE refused: stdin is not a TTY")
        return False
    print("\n" + "=" * 60)
    print("ATENÇÃO: TRADING_ENV=LIVE detectado.")
    print("Você está prestes a habilitar EXECUÇÃO REAL via EMSX.")
    print("=" * 60)
    prompt = f'Digite exatamente "{_LIVE_CONFIRMATION_PHRASE}" para confirmar: '
    try:
        answer = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        _audit("LIVE refused: confirmation aborted")
        return False
    if answer != _LIVE_CONFIRMATION_PHRASE:
        _audit("LIVE refused: confirmation phrase mismatch")
        return False
    _audit("LIVE confirmed via interactive prompt")
    return True


def get_environment() -> ExecutionEnvironment:
    """Resolve o ambiente atual a partir da variável TRADING_ENV.

    Default seguro: ausência, valor inválido ou falha de confirmação caem em PAPER.
    """
    raw = os.environ.get(_TRADING_ENV_VAR, "").strip().lower()

    if raw == ExecutionEnvironment.LIVE.value:
        if _confirm_live_interactive():
            _audit("ENV resolved: LIVE")
            return ExecutionEnvironment.LIVE
        _audit("ENV fallback to PAPER: LIVE not confirmed")
        return ExecutionEnvironment.PAPER

    if raw and raw != ExecutionEnvironment.PAPER.value:
        _audit(f"ENV fallback to PAPER: invalid TRADING_ENV={raw!r}")
    else:
        _audit("ENV resolved: PAPER")
    return ExecutionEnvironment.PAPER


# Estado inicial obrigatório no carregamento do módulo. O bootstrap do app
# deve sobrescrever via `CURRENT_ENV = get_environment()` em um único ponto
# de entrada — nunca em locais aleatórios do código.
CURRENT_ENV: ExecutionEnvironment = ExecutionEnvironment.PAPER


def is_paper(env: ExecutionEnvironment | None = None) -> bool:
    return (env if env is not None else CURRENT_ENV) is ExecutionEnvironment.PAPER


def is_live(env: ExecutionEnvironment | None = None) -> bool:
    return (env if env is not None else CURRENT_ENV) is ExecutionEnvironment.LIVE
