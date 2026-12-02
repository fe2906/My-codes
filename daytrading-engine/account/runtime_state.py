"""Snapshot do estado runtime do paper, escrito em arquivo JSON pra que
o dashboard mostre dados ao vivo sem precisar de IPC (cada um lê o DB
que pode estar locked, e o paper expõe extras como pos atual, P&L do dia,
status do feed).

Reader (dashboard): chama `RuntimeState.read()` — devolve None se ainda
não foi escrito.

Writer (paper): instancia `RuntimeStateWriter(...)` e chama `update(...)`
periodicamente (ex.: a cada bar) com os dados frescos.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "cache" / "runtime_state.json"
)


@dataclass
class RuntimeState:
    paper_run_id: str
    started_at: float
    updated_at: float
    feed_connection_down: bool
    reconnect_count: int
    positions: dict[str, int]            # ticker -> qty signed
    last_prices: dict[str, float]        # ticker -> last close (do bus)
    realized_today_gross: float
    realized_today_fees: float
    realized_today_net: float
    kill_switch_armed: bool
    kill_reason: str | None              # opcional, código curto
    n_fills_today: int
    strategy_ids: list[str] = field(default_factory=list)
    disabled_strategies: list[str] = field(default_factory=list)
    # Trades abertos do run atual (uma entrada por leg FIFO ainda em aberto).
    # Cada item: {ticker, side, qty, entry_price, strategy_id, entry_ts,
    #             current_price, unrealized_pnl}
    open_legs: list[dict] = field(default_factory=list)
    unrealized_pnl: float = 0.0

    @classmethod
    def read(cls, path: Path | None = None) -> "RuntimeState | None":
        p = Path(path) if path else DEFAULT_STATE_PATH
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
        try:
            return cls(**data)
        except TypeError:
            return None


class RuntimeStateWriter:
    """Escreve `runtime_state.json` de forma atômica."""

    def __init__(
        self,
        paper_run_id: str,
        path: Path | None = None,
    ) -> None:
        self._path = Path(path) if path else DEFAULT_STATE_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._run_id = paper_run_id
        self._started = time.time()

    def update(
        self,
        *,
        feed_down: bool,
        reconnect_count: int,
        positions: dict[str, int],
        last_prices: dict[str, float],
        realized_today_gross: float,
        realized_today_fees: float,
        kill_switch_armed: bool,
        kill_reason: str | None,
        n_fills_today: int,
        strategy_ids: list[str] | None = None,
        disabled_strategies: list[str] | None = None,
        open_legs: list[dict] | None = None,
        unrealized_pnl: float = 0.0,
    ) -> None:
        state: dict[str, Any] = {
            "paper_run_id": self._run_id,
            "started_at": self._started,
            "updated_at": time.time(),
            "feed_connection_down": bool(feed_down),
            "reconnect_count": int(reconnect_count),
            "positions": {k: int(v) for k, v in positions.items()},
            "last_prices": {k: float(v) for k, v in last_prices.items()},
            "realized_today_gross": float(realized_today_gross),
            "realized_today_fees": float(realized_today_fees),
            "realized_today_net": float(realized_today_gross - realized_today_fees),
            "kill_switch_armed": bool(kill_switch_armed),
            "kill_reason": kill_reason,
            "n_fills_today": int(n_fills_today),
            "strategy_ids": list(strategy_ids or []),
            "disabled_strategies": list(disabled_strategies or []),
            "open_legs": list(open_legs or []),
            "unrealized_pnl": float(unrealized_pnl),
        }
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        # Em Windows o os.replace falha com PermissionError se o destino
        # estiver aberto por outro processo (dashboard lendo, antivírus).
        # Retry curto cobre esse caso transient sem mascarar erro real.
        last_exc: Exception | None = None
        for _ in range(5):
            try:
                os.replace(tmp, self._path)
                return
            except PermissionError as exc:
                last_exc = exc
                time.sleep(0.05)
        if last_exc is not None:
            raise last_exc
