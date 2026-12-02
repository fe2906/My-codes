"""Engine B — fair value / valor.

Estima uma probabilidade independente para o resultado e compara com o preço
de mercado. NÃO é risk-free: carrega risco de modelo. Por isso fica em seção
própria do relatório, com confiança < 1 e fontes citadas.
"""

from polymarket_arb.engines.fair_value.base import (
    FairValueEstimate,
    NullBackend,
    ResearchBackend,
    scan_fair_value,
)

__all__ = ["FairValueEstimate", "NullBackend", "ResearchBackend", "scan_fair_value"]
