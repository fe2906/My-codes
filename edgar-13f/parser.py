"""Parsers para 13F primary_doc.xml e Information Table.

Notas sobre unidades:
- A SEC mudou em 2022 a regra para que `value` na Information Table seja em
  USD (não mais milhares). Detectamos pela versão do schema XSD declarada no XML:
  se contém '/2022/' (ou mais novo) → value já está em USD.
  Caso contrário → multiplicar por 1000.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from lxml import etree


@dataclass
class HoldingRow:
    cusip: str
    issuer_name: str
    class_title: str | None
    value_usd: float
    shares: int
    sh_prn: str | None         # SH ou PRN
    put_call: str | None       # PUT, CALL, ou None
    investment_discretion: str | None


@dataclass
class CoverPage:
    report_calendar_or_quarter: str | None  # ex: 03-31-2025
    is_amendment: bool
    table_value_total: float | None         # da cover page (já em USD após 2022)
    table_entry_total: int | None


def _strip_ns(tag) -> str:
    # Comentários/processing instructions do lxml têm .tag = função, não str
    # ("argument of type 'cython_function_or_method' is not ... iterable").
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[1] if "}" in tag else tag


def _text(elem, tag: str) -> str | None:
    """Procura primeiro filho com nome local == tag (ignora namespace)."""
    if elem is None:
        return None
    for child in elem.iter():
        if _strip_ns(child.tag) == tag and child is not elem:
            return (child.text or "").strip() or None
    return None


def parse_cover_page(xml_bytes: bytes) -> CoverPage:
    root = etree.fromstring(xml_bytes)
    return CoverPage(
        report_calendar_or_quarter=_text(root, "reportCalendarOrQuarter"),
        is_amendment=(_text(root, "isAmendment") or "").lower() == "true",
        table_value_total=_to_float(_text(root, "tableValueTotal")),
        table_entry_total=_to_int(_text(root, "tableEntryTotal")),
    )


def _to_float(v: str | None) -> float | None:
    if v is None:
        return None
    try:
        return float(v.replace(",", ""))
    except ValueError:
        return None


def _to_int(v: str | None) -> int | None:
    if v is None:
        return None
    try:
        return int(float(v.replace(",", "")))
    except ValueError:
        return None


# Cutoff da mudança regulatória SEC: filings submetidos em ou após 2023-01-03
# reportam `value` em USD inteiro; antes disso, em milhares de USD.
# Ref: SEC Release No. 34-95148 (Form 13F technical amendments, 2022).
USD_CUTOFF_FILED_DATE = "2023-01-03"


def parse_information_table(
    xml_bytes: bytes, filed_date: str | None = None
) -> list[HoldingRow]:
    """Parseia a Information Table.

    `filed_date` (YYYY-MM-DD) é usado para decidir a unidade de `value`:
    - >= 2023-01-03 → USD inteiro (multiplier = 1)
    - <  2023-01-03 → milhares de USD (multiplier = 1000)
    Se omitido, assume USD inteiro (regime atual).
    """
    if filed_date is None or filed_date >= USD_CUTOFF_FILED_DATE:
        multiplier = 1
    else:
        multiplier = 1000

    root = etree.fromstring(xml_bytes)
    rows: list[HoldingRow] = []
    for elem in root.iter():
        if _strip_ns(elem.tag) != "infoTable":
            continue

        cusip = _text(elem, "cusip") or ""
        issuer = _text(elem, "nameOfIssuer") or ""
        class_title = _text(elem, "titleOfClass")
        value_raw = _to_float(_text(elem, "value")) or 0.0
        shares = _to_int(_text(elem, "sshPrnamt")) or 0
        sh_prn = _text(elem, "sshPrnamtType")
        put_call = _text(elem, "putCall")
        invest = _text(elem, "investmentDiscretion")

        rows.append(HoldingRow(
            cusip=cusip.strip().upper(),
            issuer_name=issuer.strip(),
            class_title=(class_title or "").strip() or None,
            value_usd=value_raw * multiplier,
            shares=shares,
            sh_prn=sh_prn,
            put_call=put_call,
            investment_discretion=invest,
        ))
    return rows


def aggregate_by_position(rows: Iterable[HoldingRow]) -> list[HoldingRow]:
    """Algumas gestoras reportam múltiplas linhas para a mesma posição (gestores
    diferentes / contas). Para o diff usamos a posição consolidada por CUSIP +
    classe + put/call.
    """
    bucket: dict[tuple, HoldingRow] = {}
    for r in rows:
        key = (r.cusip, r.class_title or "", r.put_call or "")
        if key in bucket:
            cur = bucket[key]
            bucket[key] = HoldingRow(
                cusip=cur.cusip,
                issuer_name=cur.issuer_name,
                class_title=cur.class_title,
                value_usd=cur.value_usd + r.value_usd,
                shares=cur.shares + r.shares,
                sh_prn=cur.sh_prn,
                put_call=cur.put_call,
                investment_discretion=cur.investment_discretion,
            )
        else:
            bucket[key] = r
    return list(bucket.values())
