"""Futuro de DI de 1 dia (DI1) da B3: conversão PU <-> taxa, DV01 e vencimentos.

O DI1 é negociado em taxa (% a.a., base 252) e liquida pelo PU, o valor presente de 100.000 pontos
no vencimento:

    PU = 100.000 / (1 + taxa)^(DU/252)          taxa = (100.000 / PU)^(252/DU) - 1

DU é o número de dias úteis entre a data de referência (exclusive) e o vencimento (inclusive).
O vencimento é o primeiro dia útil do mês do contrato, identificado pela letra do mês e pelo ano
(F27 = janeiro de 2027).

A B3 cota a taxa com 3 casas decimais (em %) e o PU de ajuste com 2 casas. Aqui não arredondamos
por padrão; use ``casas_pu`` se precisar reproduzir o arredondamento.
"""
from __future__ import annotations

from datetime import date

import numpy as np

VALOR_FACE = 100_000.0
LETRAS_MES = "FGHJKMNQUVXZ"   # janeiro..dezembro


def pu_di1(taxa, du, valor_face: float = VALOR_FACE, casas_pu: int | None = None):
    """PU do DI1 dada a taxa (decimal, base 252) e os dias úteis até o vencimento."""
    pu = valor_face / np.power(1.0 + np.asarray(taxa, dtype=float), np.asarray(du, dtype=float) / 252.0)
    if casas_pu is not None:
        pu = np.round(pu, casas_pu)
    return float(pu) if np.ndim(pu) == 0 else pu


def taxa_di1(pu, du, valor_face: float = VALOR_FACE):
    """Taxa (decimal, base 252) implícita no PU do DI1."""
    du = np.asarray(du, dtype=float)
    if np.any(du <= 0):
        raise ValueError("DU precisa ser positivo")
    tx = np.power(valor_face / np.asarray(pu, dtype=float), 252.0 / du) - 1.0
    return float(tx) if np.ndim(tx) == 0 else tx


def dv01_di1(taxa, du, valor_face: float = VALOR_FACE):
    """Variação do PU para +1 ponto-base (0,01%) na taxa, pela derivada: -PU·(DU/252)/(1+taxa)·0,0001.

    É negativa: taxa sobe, PU cai. Quem está "tomado" em taxa (vendido em PU) ganha com a alta.
    """
    taxa, du = np.asarray(taxa, dtype=float), np.asarray(du, dtype=float)
    d = -pu_di1(taxa, du, valor_face) * (du / 252.0) / (1.0 + taxa) * 1e-4
    return float(d) if np.ndim(d) == 0 else d


def vencimento_di1(codigo: str, calendario) -> date:
    """Data de vencimento a partir do código ("F27", "DI1F27"): 1º dia útil do mês."""
    c = codigo.strip().upper().removeprefix("DI1")
    if len(c) != 3 or c[0] not in LETRAS_MES or not c[1:].isdigit():
        raise ValueError(f"código de DI1 inválido: {codigo!r}")
    return calendario.primeiro_dia_util_do_mes(2000 + int(c[1:]), LETRAS_MES.index(c[0]) + 1)


def codigo_di1(vencimento: date) -> str:
    """Código do contrato ("F27") para uma data de vencimento."""
    return f"{LETRAS_MES[vencimento.month - 1]}{vencimento.year % 100:02d}"


def proximos_contratos(data_base, n: int, calendario, meses: str = LETRAS_MES) -> list[tuple[str, date, int]]:
    """Os ``n`` próximos vencimentos de DI1 (código, vencimento, DU) depois da data-base.

    ``meses`` filtra as letras (ex.: "FNV" para jan/jul/out). A B3 lista vencimentos mensais no curto
    prazo e só alguns meses no longo; aqui a lista é teórica.
    """
    base = np.datetime64(data_base, "D").astype(object)
    ano, mes, saida = base.year, base.month, []
    while len(saida) < n:
        letra = LETRAS_MES[mes - 1]
        if letra in meses:
            venc = calendario.primeiro_dia_util_do_mes(ano, mes)
            du = calendario.dias_uteis(base, venc)
            if du > 0:
                saida.append((f"{letra}{ano % 100:02d}", venc, int(du)))
        mes += 1
        if mes > 12:
            ano, mes = ano + 1, 1
    return saida
