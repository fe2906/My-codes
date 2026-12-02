"""Rótulos de métricas gerados a partir dos parâmetros.

O núcleo R (R/utilitarios.R) usa exatamente as mesmas regras: o nome de cada
métrica sai da janela e da confiança, nunca de um texto digitado à mão. Assim
o rótulo não tem como divergir do cálculo (ex.: um log dizendo 95% para um
cálculo feito a 99%).
"""
from __future__ import annotations


def rotulo_confianca(conf: float) -> str:
    """0.95 -> '95'; 0.999 -> '99.9'; 0.99966 -> '99.966'."""
    return f"{conf * 100:.3f}".rstrip("0").rstrip(".")


def rotulo_janela(janela: int, dias_ano: int = 252) -> str:
    """252 -> '1a'; 1764 -> '7a'; 90 -> '90d'."""
    janela = int(janela)
    return f"{janela // dias_ano}a" if janela % dias_ano == 0 else f"{janela}d"


def nome_cenario(janela: int, conf: float, dias_ano: int = 252) -> str:
    """Nome do cenário de ES: es_<janela>_<confiança>, ex.: es_7a_99."""
    return f"es_{rotulo_janela(janela, dias_ano)}_{rotulo_confianca(conf)}"


def rotulo_participacao(part: float) -> str:
    """0.25 -> '25'; 1.0 -> '100' (participação no volume médio diário)."""
    return f"{part * 100:g}"
