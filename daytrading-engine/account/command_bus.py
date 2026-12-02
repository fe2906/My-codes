"""Command bus file-based entre o dashboard (writer) e o paper runner (reader).

Caso de uso: o dashboard precisa pedir ao paper "fechar todas as posições
agora" ou "resetar PaperExecutor" sem ter um canal IPC explícito. SQLite
seria opção mas o paper já lê outras DBs; o caminho mais simples e
auditável é arquivos em `data/cache/cmds/`.

Cada comando é um arquivo `<ts>__<name>__<id>.cmd` cujo conteúdo é JSON
com `data`. O paper polla o diretório a cada bar; após processar move
para `data/cache/cmds/done/`. Histórico fica auditável.

Comandos suportados (paper trata via `dispatch_command`):
- `flatten_all`: força flatten EOD em todos os mercados ativos imediatamente.
- `reset_positions`: zera posições do PaperExecutor sem fechar via mercado
  (use só com posições zeradas; pra zerar trades abertos use flatten antes).
- `reset_history`: dashboard apaga a tabela `fills`. Esse comando NÃO precisa
  do paper (dashboard executa direto), incluído aqui só por simetria.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CMD_DIR = (
    Path(__file__).resolve().parents[1] / "data" / "cache" / "cmds"
)


@dataclass
class Command:
    name: str
    data: dict[str, Any]
    issued_at: float        # epoch seconds (UTC)
    cmd_id: str
    file_path: Path


class CommandBus:
    def __init__(self, cmd_dir: Path | None = None) -> None:
        self._dir = Path(cmd_dir) if cmd_dir else DEFAULT_CMD_DIR
        self._dir.mkdir(parents=True, exist_ok=True)
        (self._dir / "done").mkdir(parents=True, exist_ok=True)

    def enqueue(self, name: str, data: dict[str, Any] | None = None) -> str:
        """Escreve um comando no diretório. Retorna o cmd_id."""
        cmd_id = uuid.uuid4().hex[:12]
        ts = time.time()
        payload = {"name": name, "data": data or {}, "issued_at": ts, "cmd_id": cmd_id}
        # Nome do arquivo começa com epoch-int para ordenação cronológica.
        fn = f"{int(ts):010d}__{name}__{cmd_id}.cmd"
        path = self._dir / fn
        tmp = path.with_suffix(".cmd.tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)        # atômico
        return cmd_id

    def poll(self) -> list[Command]:
        """Lista comandos pendentes em ordem cronológica. Não consome."""
        out: list[Command] = []
        for p in sorted(self._dir.glob("*.cmd")):
            try:
                payload = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            out.append(Command(
                name=str(payload.get("name", "")),
                data=dict(payload.get("data") or {}),
                issued_at=float(payload.get("issued_at", 0.0)),
                cmd_id=str(payload.get("cmd_id", "")),
                file_path=p,
            ))
        return out

    def mark_done(self, cmd: Command, result: dict[str, Any] | None = None) -> None:
        """Move o arquivo para `done/`, anexando resultado (auditoria)."""
        done = self._dir / "done" / cmd.file_path.name
        if result is not None:
            try:
                payload = json.loads(cmd.file_path.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
            payload["result"] = result
            payload["completed_at"] = time.time()
            done.write_text(json.dumps(payload), encoding="utf-8")
            try:
                cmd.file_path.unlink()
            except FileNotFoundError:
                pass
        else:
            try:
                os.replace(cmd.file_path, done)
            except FileNotFoundError:
                pass
