"""Fetchers e parsers SEC pra:
- Schedule 13D/13G (compras ≥5% de capital reportadas pela gestora)
- Form 4 (insider transactions: compra/venda de ações da própria empresa)

Reusa edgar.EdgarClient (rate limit + cache).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from lxml import etree

import edgar


# ----------------------------------------------------------------------------
# Schedule 13D / 13G
# ----------------------------------------------------------------------------

OWNERSHIP_FORMS = (
    "SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A",
    "SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G", "SCHEDULE 13G/A",
)


@dataclass
class OwnershipFilingRef:
    accession_number: str
    cik: str                # CIK da gestora (filer)
    form_type: str
    filed_date: str
    primary_document: str

    @property
    def acc_no_dashes(self) -> str:
        return self.accession_number.replace("-", "")

    @property
    def is_amendment(self) -> bool:
        return self.form_type.endswith("/A")


def list_ownership_filings(
    client: edgar.EdgarClient, cik: str, since_date: str,
    limit: int = 50,
) -> list[OwnershipFilingRef]:
    """Lista SC 13D/13G/A da gestora (CIK), filed em ou após `since_date`."""
    data = client.submissions(cik)
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accessions = recent.get("accessionNumber", [])
    filed = recent.get("filingDate", [])
    prim_docs = recent.get("primaryDocument", [])

    out: list[OwnershipFilingRef] = []
    for i, form in enumerate(forms):
        if form not in OWNERSHIP_FORMS:
            continue
        if filed[i] < since_date:
            continue
        out.append(OwnershipFilingRef(
            accession_number=accessions[i], cik=cik, form_type=form,
            filed_date=filed[i], primary_document=prim_docs[i],
        ))
        if len(out) >= limit:
            break
    return out


@dataclass
class OwnershipData:
    issuer_name: str | None
    issuer_cik: str | None
    cusip: str | None
    class_title: str | None
    event_date: str | None
    shares_owned: int | None
    percent_class: float | None
    sole_voting: int | None
    shared_voting: int | None


def _strip_ns(tag) -> str:
    # Comentários/processing instructions do lxml têm .tag = função, não str.
    # Sem este guard, 98 filings 13D/G quebraram em 24/11/2026 com
    # "argument of type 'cython_function_or_method' is not ... iterable".
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[1] if "}" in tag else tag


def _text_local(root, tag: str) -> str | None:
    """Procura primeiro descendente com nome local == tag (ignora namespace)."""
    for el in root.iter():
        if _strip_ns(el.tag) == tag and el is not root:
            t = (el.text or "").strip()
            if t:
                return t
    return None


def _to_int(v):
    if v is None:
        return None
    try:
        return int(float(str(v).replace(",", "")))
    except Exception:
        return None


def _to_float(v):
    if v is None:
        return None
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except Exception:
        return None


def parse_13dg(xml_bytes: bytes) -> OwnershipData:
    """Parsa primary_doc.xml de um SC 13D/13G (formato moderno, ~2024+).

    Tags reais usadas pela SEC (schema schedule13g/d):
    - <issuerCusipNumber>, <issuerCik>, <issuerName>
    - <securitiesClassTitle>
    - <eventDateRequiresFilingThisStatement>
    - <classPercent>
    - <reportingPersonBeneficiallyOwnedAggregateNumberOfShares>
    - <soleVotingPower>, <sharedVotingPower>

    Filings legados sem XML estruturado retornam tudo None.
    """
    try:
        root = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError:
        return OwnershipData(None, None, None, None, None, None, None, None, None)

    return OwnershipData(
        issuer_name=_text_local(root, "issuerName"),
        issuer_cik=_text_local(root, "issuerCik") or _text_local(root, "cik"),
        cusip=(_text_local(root, "issuerCusipNumber")
               or _text_local(root, "issuerCusip")
               or _text_local(root, "cusip")),
        class_title=(_text_local(root, "securitiesClassTitle")
                     or _text_local(root, "titleOfClass")
                     or _text_local(root, "securityName")),
        event_date=(_text_local(root, "eventDateRequiresFilingThisStatement")
                    or _text_local(root, "dateOfEvent")
                    or _text_local(root, "eventDate")),
        shares_owned=_to_int(
            _text_local(root, "reportingPersonBeneficiallyOwnedAggregateNumberOfShares")
            or _text_local(root, "amountBeneficiallyOwned")
            or _text_local(root, "amountOwned")
            or _text_local(root, "sharesOwnedAggregate")
        ),
        percent_class=_to_float(
            _text_local(root, "classPercent")
            or _text_local(root, "percentClass")
            or _text_local(root, "percentOfClass")
        ),
        sole_voting=_to_int(_text_local(root, "soleVotingPower")),
        shared_voting=_to_int(_text_local(root, "sharedVotingPower")),
    )


# ----------------------------------------------------------------------------
# Form 4 (insider transactions)
# ----------------------------------------------------------------------------

FORM4_FORMS = ("4", "4/A")


@dataclass
class Form4Ref:
    accession_number: str
    cik: str                # CIK da empresa (issuer) — `cik` é o nome esperado por fetch_document
    form_type: str
    filed_date: str
    primary_document: str

    @property
    def acc_no_dashes(self) -> str:
        return self.accession_number.replace("-", "")

    @property
    def issuer_cik(self) -> str:    # alias semântico
        return self.cik


def list_form4_filings(
    client: edgar.EdgarClient, issuer_cik: str, since_date: str,
    limit: int = 100,
) -> list[Form4Ref]:
    """Lista Form 4 cujo issuer é a empresa de CIK `issuer_cik`."""
    data = client.submissions(issuer_cik)
    recent = data.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accessions = recent.get("accessionNumber", [])
    filed = recent.get("filingDate", [])
    prim_docs = recent.get("primaryDocument", [])

    out: list[Form4Ref] = []
    for i, form in enumerate(forms):
        if form not in FORM4_FORMS:
            continue
        if filed[i] < since_date:
            continue
        out.append(Form4Ref(
            accession_number=accessions[i], cik=issuer_cik,
            form_type=form, filed_date=filed[i],
            primary_document=prim_docs[i],
        ))
        if len(out) >= limit:
            break
    return out


@dataclass
class Form4Transaction:
    is_derivative: bool
    transaction_date: str | None
    transaction_code: str | None        # P, S, M, A, etc.
    security_title: str | None
    shares: float | None
    price_per_share: float | None
    shares_after: float | None
    direct_ownership: bool              # D=Direct, I=Indirect


@dataclass
class Form4Data:
    issuer_cik: str | None
    issuer_name: str | None
    issuer_ticker: str | None
    reporter_cik: str | None
    reporter_name: str | None
    reporter_relationship: str | None   # ex: "Director", "Officer: CEO"
    transactions: list[Form4Transaction]


def _form4_text(elem, tag: str) -> str | None:
    """Procura primeiro descendente com nome local == tag, pega <value>."""
    for el in elem.iter():
        if _strip_ns(el.tag) != tag:
            continue
        # Em Form 4, geralmente o conteúdo está em <value>
        v = None
        for child in el:
            if _strip_ns(child.tag) == "value":
                v = (child.text or "").strip()
                break
        if v:
            return v
        t = (el.text or "").strip()
        if t:
            return t
    return None


def _form4_relationship(root) -> str | None:
    parts = []
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag in ("isDirector", "isOfficer", "isTenPercentOwner", "isOther"):
            v = None
            for c in el:
                if _strip_ns(c.tag) == "value":
                    v = (c.text or "").strip()
                    break
            v = v or (el.text or "").strip()
            if v in ("1", "true", "True"):
                if tag == "isDirector":
                    parts.append("Director")
                elif tag == "isOfficer":
                    title = _form4_text(root, "officerTitle")
                    parts.append(f"Officer: {title}" if title else "Officer")
                elif tag == "isTenPercentOwner":
                    parts.append("10% Owner")
                elif tag == "isOther":
                    other = _form4_text(root, "otherText")
                    parts.append(f"Other: {other}" if other else "Other")
    return ", ".join(parts) if parts else None


def parse_form4(xml_bytes: bytes) -> Form4Data:
    try:
        root = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError:
        return Form4Data(None, None, None, None, None, None, [])

    issuer_cik = _form4_text(root, "issuerCik")
    issuer_name = _form4_text(root, "issuerName")
    issuer_ticker = _form4_text(root, "issuerTradingSymbol")
    reporter_cik = _form4_text(root, "rptOwnerCik")
    reporter_name = _form4_text(root, "rptOwnerName")
    relationship = _form4_relationship(root)

    transactions: list[Form4Transaction] = []
    for is_deriv, table_tag, txn_tag in [
        (False, "nonDerivativeTable", "nonDerivativeTransaction"),
        (True, "derivativeTable", "derivativeTransaction"),
    ]:
        for el in root.iter():
            if _strip_ns(el.tag) != table_tag:
                continue
            for tx in el.iter():
                if _strip_ns(tx.tag) != txn_tag:
                    continue
                txn = Form4Transaction(
                    is_derivative=is_deriv,
                    transaction_date=_form4_text(tx, "transactionDate"),
                    transaction_code=_form4_text(tx, "transactionCode"),
                    security_title=_form4_text(tx, "securityTitle"),
                    shares=_to_float(_form4_text(tx, "transactionShares")),
                    price_per_share=_to_float(_form4_text(tx, "transactionPricePerShare")),
                    shares_after=_to_float(_form4_text(tx, "sharesOwnedFollowingTransaction")),
                    direct_ownership=(_form4_text(tx, "directOrIndirectOwnership") == "D"),
                )
                transactions.append(txn)
    return Form4Data(
        issuer_cik=issuer_cik, issuer_name=issuer_name,
        issuer_ticker=issuer_ticker, reporter_cik=reporter_cik,
        reporter_name=reporter_name, reporter_relationship=relationship,
        transactions=transactions,
    )


def find_xml_doc(client: edgar.EdgarClient, ref) -> str | None:
    """Localiza o XML estruturado no index do filing.

    Pra 13D/G mais novos: 'primary_doc.xml'.
    Pra Form 4: 'edgar_*.xml' ou similar; o primary_doc costuma ser o XML.

    Se o primary document (do feed submissions) já é XML, usa direto, sem
    consultar o index.json: a SEC devolve 404 no index.json de alguns filings
    publicados (ex.: BNY 13G/A de 22/10/2026 seguia 404 em 24/11). O caminho
    'xslSCHEDULE_13G_X02/primary_doc.xml' é a versão renderizada; o XML cru
    fica na raiz da pasta com o mesmo nome.
    """
    primary_base = ref.primary_document.rsplit("/", 1)[-1]
    if primary_base.lower().endswith(".xml"):
        return primary_base

    idx = client.filing_index(ref)
    items = idx.get("directory", {}).get("item", [])
    xml_files = [it["name"] for it in items if it["name"].lower().endswith(".xml")]
    if not xml_files:
        return None
    primary = ref.primary_document.rsplit("/", 1)[-1].lower()
    if primary in [f.lower() for f in xml_files]:
        return next(f for f in xml_files if f.lower() == primary)
    return xml_files[0]
