"""
Calendário de dias úteis (ANBIMA): fins de semana + feriados nacionais.

Os feriados vêm do sistema interno (tabela `feriados`). Se a leitura falhar, o calendário cai para
"só fins de semana" e registra aviso no log, em vez de falhar em silêncio.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Callable, Iterable

log = logging.getLogger(__name__)


class Calendario:
    def __init__(self, feriados: Iterable[dt.date] | Callable[[], Iterable[dt.date]] = ()):
        self._fonte = feriados
        self._feriados: set[dt.date] | None = None

    @property
    def feriados(self) -> set[dt.date]:
        if self._feriados is None:
            try:
                fonte = self._fonte() if callable(self._fonte) else self._fonte
                self._feriados = set(fonte)
            except Exception as e:  # noqa: BLE001 - calendário degradado não derruba a API
                log.warning("feriados indisponíveis (%s: %s); usando só fins de semana", type(e).__name__, e)
                self._feriados = set()
        return self._feriados

    def eh_dia_util(self, d: dt.date) -> bool:
        return d.weekday() < 5 and d not in self.feriados

    def dia_util_anterior(self, d: dt.date, n: int = 1) -> dt.date:
        """n-ésimo dia útil estritamente anterior a d."""
        atual = d
        for _ in range(n):
            atual -= dt.timedelta(days=1)
            while not self.eh_dia_util(atual):
                atual -= dt.timedelta(days=1)
        return atual

    def d_menos_1(self, hoje: dt.date | None = None) -> dt.date:
        return self.dia_util_anterior(hoje or dt.date.today(), 1)
