"""Adapters das fontes (um por origem de dado, todos atrás das interfaces de `base`)."""
from __future__ import annotations

from ..config import Config
from .adm_xml import AdmXmlAnbima
from .base import FonteAdministrador, FonteBroker, FonteSistema
from .broker_api import BrokerApiMock, BrokerApiRest
from .broker_ibkr_csv import BrokerIbkrCsv
from .sistema_sqlite import SistemaSQLite

__all__ = ["FonteAdministrador", "FonteBroker", "FonteSistema", "AdmXmlAnbima", "SistemaSQLite",
           "BrokerApiMock", "BrokerApiRest", "BrokerIbkrCsv", "criar_fontes"]


def criar_fontes(config: Config) -> tuple[FonteAdministrador, FonteSistema, dict[str, FonteBroker]]:
    """Instancia os adapters a partir da config. Nada é conectado aqui (nem rede, nem banco)."""
    adm = AdmXmlAnbima(config.caminhos.carteiras_xml)
    sistema = SistemaSQLite(config.caminhos.banco_sqlite)
    brokers: dict[str, FonteBroker] = {
        "api_mock": BrokerApiMock(config.caminhos.broker_api_mock, config.broker_api_rest.campos),
        "api_rest": BrokerApiRest(config.broker_api_rest),
        "ibkr_csv": BrokerIbkrCsv(config.caminhos.extratos_ibkr),
    }
    return adm, sistema, brokers
