"""Toggle de estratégias em runtime — dashboard pode habilitar/desabilitar
estratégias sem reiniciar o paper.

Estado é um arquivo JSON `data/cache/strategy_disabled.json` com a lista
de strategy IDs que devem ser ignoradas. Ausência do arquivo (ou lista
vazia) significa "todas ativas" — comportamento padrão.

Importante: o paper continua chamando `strategy.on_bar(bar)` mesmo para
strategies desabilitadas, pra manter buffers/lookback atualizados. Apenas
o `Signal` retornado é descartado. Isso garante que ao reativar, a
strategy não esteja com state defasado.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "cache" / "strategy_disabled.json"
)


class StrategyToggle:
    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path) if path else DEFAULT_PATH
        self._path.parent.mkdir(parents=True, exist_ok=True)

    def get_disabled(self) -> set[str]:
        if not self._path.exists():
            return set()
        try:
            return set(json.loads(self._path.read_text(encoding="utf-8")))
        except Exception:
            return set()

    def set_disabled(self, disabled: set[str]) -> None:
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(sorted(disabled), indent=2),
                        encoding="utf-8")
        # Retry curto contra PermissionError em Windows quando outro
        # processo (paper) está lendo o JSON simultaneamente.
        import time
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
