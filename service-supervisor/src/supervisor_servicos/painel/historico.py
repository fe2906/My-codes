"""
Histórico por minuto do nível de cada serviço (alimenta a matriz de 24 h e os cartões).

Uma letra por minuto, uma string de 1440 caracteres por serviço por dia, guardada 8 dias em disco local:
  '.' sem dado · 's' parado · 'g' no ar · 'y' atenção · 'o' sem sinal · 'r' fora do ar
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time
from pathlib import Path

from ..util import ler_json_obj

log = logging.getLogger("painel")


class Historico:
    ORDEM = ".sgyor"                       # gravidade: sem dado < parado < ok < atenção < sem sinal < fora
    CODIGO = {"ok": "g", "aviso": "y", "grave": "o", "critico": "r", "parado": "s"}

    def __init__(self, arq: Path):
        self.arq = Path(arq)
        self.trava = threading.Lock()
        self.dias: dict[str, dict[str, str]] = {}
        self.salvo = 0.0
        dias = (ler_json_obj(self.arq) or {}).get("dias")
        if isinstance(dias, dict):                       # arquivo estranho/corrompido: começa do zero, sem cair
            for dia, svcs in dias.items():
                if isinstance(dia, str) and isinstance(svcs, dict):
                    limpo = {s: v[:1440] for s, v in svcs.items() if isinstance(s, str) and isinstance(v, str)}
                    if limpo:
                        self.dias[dia] = limpo

    def marcar(self, quando: dt.datetime, niveis: dict[str, str], salvar: bool = True) -> None:
        dia, i = quando.date().isoformat(), quando.hour * 60 + quando.minute
        with self.trava:
            d = self.dias.setdefault(dia, {})
            for svc, nivel in niveis.items():
                c = self.CODIGO.get(nivel)
                if c is None:
                    continue
                s = (d.get(svc) or "").ljust(1440, ".")[:1440]
                d[svc] = s[:i] + c + s[i + 1:]
            limite = (quando.date() - dt.timedelta(days=8)).isoformat()
            for k in [k for k in self.dias if k < limite]:
                del self.dias[k]
        if salvar and time.time() - self.salvo > 120:
            self.salvar()

    def salvar(self) -> None:
        with self.trava:
            texto = json.dumps({"versao": 1, "dias": self.dias}, separators=(",", ":"))
        try:
            self.arq.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.arq.with_name(self.arq.name + ".tmp")
            tmp.write_text(texto, encoding="utf-8")
            for _ in range(8):
                try:
                    os.replace(tmp, self.arq)
                    break
                except PermissionError:          # antivírus/indexador segurando o arquivo
                    time.sleep(0.25)
        except OSError as e:
            log.warning("histórico: não consegui gravar (%s)", e)
        self.salvo = time.time()

    def _minutos(self, svc: str, inicio: dt.datetime, fim: dt.datetime) -> str:
        partes, t = [], inicio.replace(second=0, microsecond=0)
        with self.trava:
            while t < fim:
                s = (self.dias.get(t.date().isoformat()) or {}).get(svc)
                i = t.hour * 60 + t.minute
                ate = min(fim, dt.datetime.combine(t.date() + dt.timedelta(days=1), dt.time()))
                n = int((ate - t).total_seconds() // 60)
                partes.append(s[i:i + n].ljust(n, ".") if s else "." * n)
                t = ate
        return "".join(partes)

    def faixa(self, svc: str, agora: dt.datetime, reinicios=(), horas: int = 24, balde_min: int = 30) -> dict:
        n = horas * 60 // balde_min
        base = agora.replace(minute=(agora.minute // balde_min) * balde_min, second=0, microsecond=0)
        inicio = base - dt.timedelta(minutes=balde_min * (n - 1))
        fim = agora.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
        mins = self._minutos(svc, inicio, fim)
        baldes = []
        for k in range(n):
            pedaco = mins[k * balde_min:(k + 1) * balde_min]
            cont = {c: pedaco.count(c) for c in "gyors" if pedaco.count(c)}
            codigo = max(cont, key=self.ORDEM.index) if cont else "."
            t0 = inicio + dt.timedelta(minutes=balde_min * k)
            r = sum(1 for x in reinicios if t0.timestamp() <= x < t0.timestamp() + balde_min * 60)
            baldes.append({"t": t0.isoformat(timespec="minutes"), "c": codigo, "n": cont, "r": r})
        semana = self._minutos(svc, agora - dt.timedelta(days=7), fim)
        return {"baldes": baldes, "uptime_24h": self._uptime(mins), "uptime_7d": self._uptime(semana),
                "minutos_24h": sum(mins.count(c) for c in "gyor")}

    @staticmethod
    def _uptime(mins: str) -> float | None:
        conhecidos = sum(mins.count(c) for c in "gyor")
        return round((mins.count("g") + mins.count("y")) / conhecidos * 100, 2) if conhecidos else None

    def desde(self) -> str | None:
        with self.trava:
            for dia in sorted(self.dias):
                idx = [len(s) - len(s.lstrip(".")) for s in self.dias[dia].values() if s.strip(".")]
                if idx:
                    i = min(idx)
                    return f"{dia}T{i // 60:02d}:{i % 60:02d}"
        return None
