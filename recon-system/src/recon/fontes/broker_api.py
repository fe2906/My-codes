"""
Fonte 3 (fundos locais) - BROKER via API de posições.

A posição econômica líquida por símbolo é:

    líquida = custódia - tomado em aluguel

Ações em custódia entram positivas, incluindo as DOADAS em aluguel (continuam sendo do fundo);
as TOMADAS em aluguel (vendidas a descoberto) entram negativas. A API expõe dois recursos:
"custodia" (quantidade em custódia por símbolo) e "aluguel" (tomado/doado na abertura + novos).

Dois adapters com a mesma interface e a mesma regra de cálculo (`BrokerApiBase`):

    BrokerApiMock  lê respostas gravadas em JSON (<pasta>/<conta>_<AAAAMMDD>.json). Sem rede.
    BrokerApiRest  chama a API real: URL e token Bearer lidos de variáveis de ambiente, paginação,
                   timeout. Se o broker não tiver a posição da data pedida, por padrão FALHA;
                   com `aceitar_posicao_corrente: true` usa a posição atual e registra aviso.

Os nomes dos campos são configuráveis (`broker_api_rest.campos`), para adaptar a outro layout.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from abc import abstractmethod
from pathlib import Path
from typing import Callable

from ..config import BrokerRestCfg, Fundo
from ..modelos import BookBroker, PosicaoBroker
from ..normalizacao import norm_isin, to_float
from .base import FonteBroker

log = logging.getLogger(__name__)

CAMPOS_PADRAO = {
    "simbolo": "symbol",
    "isin": "isin",
    "custodia": "qtd_d0",
    "tomado": ["tomado_abertura", "tomado_novos"],
    "doado": ["doado_abertura", "doado_novos"],
}


def _soma(registro: dict, chaves) -> float:
    if isinstance(chaves, str):
        chaves = [chaves]
    return sum(to_float(registro.get(c)) for c in chaves)


def montar_book(custodia: list[dict], aluguel: list[dict], campos: dict | None = None) -> list[PosicaoBroker]:
    """Consolida custódia e aluguel por símbolo: líquida = custódia - tomado."""
    c = {**CAMPOS_PADRAO, **(campos or {})}
    book: dict[str, PosicaoBroker] = {}

    def slot(reg: dict) -> PosicaoBroker | None:
        simbolo = str(reg.get(c["simbolo"]) or "").strip()
        if not simbolo:
            return None
        p = book.setdefault(simbolo, PosicaoBroker(simbolo=simbolo, isin="", qtd=0.0))
        if not p.isin:
            p.isin = norm_isin(reg.get(c["isin"]))
        return p

    for reg in custodia:
        p = slot(reg)
        if p:
            p.custodia += _soma(reg, c["custodia"])
    for reg in aluguel:
        p = slot(reg)
        if p:
            p.tomado += _soma(reg, c["tomado"])
            p.doado += _soma(reg, c["doado"])
    for p in book.values():
        p.qtd = p.custodia - p.tomado
    return list(book.values())


class BrokerApiBase(FonteBroker):
    tipo = "Broker (API)"
    casa_por_ticker = True

    def __init__(self, campos: dict | None = None):
        self.campos = campos or {}

    @abstractmethod
    def _registros(self, recurso: str, conta: str, data: dt.date) -> tuple[list[dict], list[str], str]:
        """Devolve (registros, avisos, origem) de um recurso ('custodia' ou 'aluguel')."""

    def posicoes(self, fundo: Fundo, data: dt.date) -> BookBroker:
        custodia, av1, origem = self._registros("custodia", fundo.conta_broker, data)
        aluguel, av2, _ = self._registros("aluguel", fundo.conta_broker, data)
        avisos = list(dict.fromkeys(av1 + av2))
        posicoes = montar_book(custodia, aluguel, self.campos)
        log.info("%s conta %s: %d símbolos", self.tipo, fundo.conta_broker, len(posicoes))
        return BookBroker(tipo=self.tipo, posicoes=posicoes, casa_por_ticker=True, origem=origem,
                          data_arquivo=None if avisos else data, avisos=avisos)


class BrokerApiMock(BrokerApiBase):
    """Mesma interface e regra do adapter REST, lendo respostas gravadas (nenhuma chamada de rede)."""
    tipo = "Broker (API - mock)"

    def __init__(self, pasta: Path, campos: dict | None = None):
        super().__init__(campos)
        self.pasta = Path(pasta)

    def _registros(self, recurso, conta, data):
        arq = self.pasta / f"{conta}_{data:%Y%m%d}.json"
        if not arq.exists():
            raise FileNotFoundError(f"sem posição do broker para a conta {conta} em {data:%Y-%m-%d}")
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return list(dados.get(recurso, [])), [], arq.name


# --------------------------------------------------------------------------------------------
#  Adapter REST real
# --------------------------------------------------------------------------------------------
# transporte(url, headers, timeout) -> (status_http, corpo_texto). Injetável para teste sem rede.
Transporte = Callable[[str, dict, float], tuple[int, str]]


def _transporte_urllib(url: str, headers: dict, timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - URL vem da config
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


class BrokerApiRest(BrokerApiBase):
    tipo = "Broker (API)"

    def __init__(self, cfg: BrokerRestCfg, transporte: Transporte | None = None):
        super().__init__(cfg.campos)
        self.cfg = cfg
        self.transporte = transporte or _transporte_urllib

    def _credenciais(self) -> tuple[str, str]:
        url = os.environ.get(self.cfg.url_base_env, "").rstrip("/")
        token = os.environ.get(self.cfg.token_env, "")
        faltando = [n for n, v in ((self.cfg.url_base_env, url), (self.cfg.token_env, token)) if not v]
        if faltando:
            raise RuntimeError(f"defina a(s) variável(is) de ambiente {', '.join(faltando)}")
        return url, token

    def _registros(self, recurso, conta, data):
        url_base, token = self._credenciais()
        endpoint = self.cfg.endpoints[recurso]
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        n = int(self.cfg.itens_por_pagina)
        params = {"account": conta, "ref_date": data.isoformat(), "page_size": n}
        avisos: list[str] = []
        saida: list[dict] = []
        pagina = 1
        while True:
            url = f"{url_base}{endpoint}?{urllib.parse.urlencode({**params, 'page': pagina})}"
            status, corpo = self.transporte(url, headers, float(self.cfg.timeout_s))
            if status != 200:
                if status == 400 and pagina == 1 and "ref_date" in params:
                    if not self.cfg.aceitar_posicao_corrente:
                        raise RuntimeError(
                            f"broker sem posição histórica em {data:%Y-%m-%d} ({endpoint} -> 400); "
                            "defina aceitar_posicao_corrente: true para usar a posição atual")
                    params.pop("ref_date")
                    avisos.append(f"broker sem posição de {data:%Y-%m-%d}: usando a posição CORRENTE")
                    log.warning("%s %s: %s", self.tipo, endpoint, avisos[-1])
                    continue
                raise RuntimeError(f"broker {endpoint} -> HTTP {status}: {corpo[:200]}")
            lote = (json.loads(corpo) or {}).get("positions", []) or []
            saida += lote
            if len(lote) < n:
                break
            pagina += 1
        return saida, avisos, endpoint
