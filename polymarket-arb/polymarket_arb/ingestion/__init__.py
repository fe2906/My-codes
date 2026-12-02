"""Camada de ingestão read-only da Polymarket (Gamma + CLOB)."""

from polymarket_arb.ingestion.clob import ClobClient
from polymarket_arb.ingestion.gamma import GammaClient

__all__ = ["ClobClient", "GammaClient"]
