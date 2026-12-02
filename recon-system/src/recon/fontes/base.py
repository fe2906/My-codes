"""
Interfaces comuns das fontes. Cada fonte concreta é um adapter que traduz o formato de origem
para os modelos de `recon.modelos`; o motor só conversa com estas interfaces.

    FonteAdministrador  -> AdmXmlAnbima        (XML ANBIMA 4.01 em disco)
    FonteSistema        -> SistemaSQLite       (banco do sistema interno)
    FonteBroker         -> BrokerApiMock       (respostas gravadas da API, sem rede)
                           BrokerApiRest       (API REST real, token por variável de ambiente)
                           BrokerIbkrCsv       (extrato de atividade estilo IBKR)

Trocar a origem de um dado (outro banco, outro broker) é escrever um adapter novo, sem tocar no motor.
"""
from __future__ import annotations

import datetime as dt
from abc import ABC, abstractmethod

from ..config import Fundo
from ..modelos import BookBroker, CarteiraAdm, CarteiraSistema, Nav


class FonteAdministrador(ABC):
    @abstractmethod
    def carregar(self, fundo: Fundo, data: dt.date) -> CarteiraAdm:
        """Carteira oficial do administrador na data (levanta exceção se não houver arquivo)."""


class FonteSistema(ABC):
    @abstractmethod
    def posicoes(self, fundo: Fundo, data: dt.date) -> CarteiraSistema:
        """Posições do fundo no sistema interno, separadas por classe."""

    @abstractmethod
    def nav(self, entidade: str, data: dt.date) -> Nav:
        """Cota e PL da entidade na data (campos None se não houver registro)."""

    @abstractmethod
    def fx_usdbrl(self, data: dt.date) -> float | None:
        """Câmbio USDBRL usado para converter o NAV do fundo offshore."""

    @abstractmethod
    def feriados(self) -> set[dt.date]:
        """Feriados nacionais para o calendário de dias úteis."""


class FonteBroker(ABC):
    tipo: str = "Broker"
    casa_por_ticker: bool = True   # False = o broker só é casável por ISIN

    @abstractmethod
    def posicoes(self, fundo: Fundo, data: dt.date) -> BookBroker:
        """Posição econômica líquida por ativo no broker (custódia - tomado em aluguel)."""
