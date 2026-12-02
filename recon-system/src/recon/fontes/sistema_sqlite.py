"""
Fonte 2 - SISTEMA INTERNO: banco relacional do sistema de gestão (aqui, SQLite sintético criado
por `scripts/seed_banco.py`; em produção, qualquer banco com o mesmo modelo).

Tabelas usadas:
    posicao    posições diárias por entidade (fundo), produto e grupo de ativo
    produto    cadastro: nome do produto -> ISIN (ponte com ADM/broker)
    hist_nav   cota e PL diários por entidade
    precos     preços diários (câmbio USDBRL)
    feriados   feriados nacionais (calendário ANBIMA)

Convenções:
    - total_qty já vem com SINAL (short negativo).
    - financeiro em mv_brl (fundo local) ou mv_usd (fundo offshore).
    - ações BR têm produto "ACME3 BZ"; estrangeiras, "NOVA US"; futuros, ticker Bloomberg ("UCZ6 Curncy").

A conexão é aberta em modo somente leitura (PRAGMA query_only): a conciliação nunca escreve no sistema.
"""
from __future__ import annotations

import datetime as dt
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from ..config import Fundo
from ..modelos import CarteiraSistema, LinhaAcao, LinhaFuturo, LinhaTitulo, Nav
from ..normalizacao import norm_isin, radical_futuro
from .base import FonteSistema

log = logging.getLogger(__name__)


class SistemaSQLite(FonteSistema):
    def __init__(self, caminho_db: Path, produto_fx: str = "USDBRL"):
        self.caminho_db = Path(caminho_db)
        self.produto_fx = produto_fx

    def _conectar(self) -> sqlite3.Connection:
        if not self.caminho_db.exists():
            raise FileNotFoundError(
                f"banco do sistema interno não encontrado ({self.caminho_db.name}); "
                "rode: python scripts/seed_banco.py")
        cn = sqlite3.connect(self.caminho_db)
        cn.execute("PRAGMA query_only = ON")  # somente leitura (funciona também em caminho de rede)
        return cn

    def _coluna_valor(self, fundo: Fundo) -> str:
        return "mv_usd" if fundo.moeda == "USD" else "mv_brl"

    def posicoes(self, fundo: Fundo, data: dt.date) -> CarteiraSistema:
        d = data.isoformat()
        vcol = self._coluna_valor(fundo)  # nome de coluna vindo de lista fechada, não do usuário
        grupos = list(fundo.grupos_acao)
        with closing(self._conectar()) as cn:
            # ---- ações: grupos configurados por fundo (ex.: Equity, ou Equity + Swap) ----
            sql = (f"SELECT p.product, p.td_price, p.total_qty, p.{vcol}, pr.isin "
                   f"FROM posicao p LEFT JOIN produto pr ON pr.name = p.product "
                   f"WHERE p.ref_date=? AND p.entity=? AND p.asset_group IN ({','.join('?' * len(grupos))})")
            params: list = [d, fundo.entidade, *grupos]
            if fundo.filtro_pais:
                sql += " AND p.risk_country=?"
                params.append(fundo.filtro_pais)
            acoes = [LinhaAcao(ticker=r[0], isin=norm_isin(r[4]), qtd=_f(r[2]), preco=_f(r[1]), valor=_f(r[3]))
                     for r in cn.execute(sql, params)]

            # ---- futuros: agregados por produto; ISIN pelo cadastro para casar com a B3 ----
            futuros = [
                LinhaFuturo(codigo=r[0], radical=radical_futuro(r[0]), isin=norm_isin(r[3]),
                            qtd=_f(r[1]), valor=_f(r[2]))
                for r in cn.execute(
                    "SELECT p.product, SUM(p.total_qty), SUM(p.total_pl), MAX(pr.isin) "
                    "FROM posicao p LEFT JOIN produto pr ON pr.name = p.product "
                    "WHERE p.ref_date=? AND p.entity=? AND p.asset_group='Futures' "
                    "GROUP BY p.product", (d, fundo.entidade))
            ]

            # ---- títulos públicos: só fundos locais ----
            titulos = []
            if fundo.domestico:
                titulos = [
                    LinhaTitulo(codigo=r[0], isin="", qtd=_f(r[1]), valor=_f(r[2]))
                    for r in cn.execute(
                        "SELECT risk_factor, SUM(total_qty), SUM(mv_brl) FROM posicao "
                        "WHERE ref_date=? AND entity=? AND asset_group='Bond' AND risk_country='Brazil' "
                        "GROUP BY risk_factor", (d, fundo.entidade))
                ]
        log.info("sistema %s %s: %d ações, %d futuros, %d títulos", fundo.entidade, d,
                 len(acoes), len(futuros), len(titulos))
        return CarteiraSistema(acoes=acoes, futuros=futuros, titulos=titulos)

    def nav(self, entidade: str, data: dt.date) -> Nav:
        with closing(self._conectar()) as cn:
            r = cn.execute("SELECT cota, nav FROM hist_nav WHERE entity=? AND ref_date=? LIMIT 1",
                           (entidade, data.isoformat())).fetchone()
        if not r:
            return Nav()
        return Nav(cota=_f(r[0], None), pl=_f(r[1], None))

    def fx_usdbrl(self, data: dt.date) -> float | None:
        with closing(self._conectar()) as cn:
            r = cn.execute("SELECT price FROM precos WHERE product=? AND ref_date=? LIMIT 1",
                           (self.produto_fx, data.isoformat())).fetchone()
        return _f(r[0], None) if r else None

    def feriados(self) -> set[dt.date]:
        with closing(self._conectar()) as cn:
            return {dt.date.fromisoformat(r[0][:10]) for r in cn.execute("SELECT data FROM feriados")}


def _f(x, padrao: float | None = 0.0):
    try:
        return float(x) if x is not None else padrao
    except (TypeError, ValueError):
        return padrao
