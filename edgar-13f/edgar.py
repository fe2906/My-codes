"""SEC EDGAR client. Respects 10 req/s rate limit and required User-Agent."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import requests


SEC_BASE_DATA = "https://data.sec.gov"
SEC_BASE_ARCHIVES = "https://www.sec.gov/Archives"

# SEC exige User-Agent identificável (nome + e-mail de contato). Defina SEC_USER_AGENT
# no ambiente ou passe --user-agent na CLI. Não use e-mail de outra pessoa.
DEFAULT_USER_AGENT = os.environ.get("SEC_USER_AGENT", "Seu Nome seu.email@exemplo.com")


class RateLimiter:
    """Limita a `max_per_sec` requisições por segundo (token bucket simples)."""

    def __init__(self, max_per_sec: float = 8.0):
        self.min_interval = 1.0 / max_per_sec
        self.last_call = 0.0

    def wait(self) -> None:
        elapsed = time.monotonic() - self.last_call
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self.last_call = time.monotonic()


@dataclass
class FilingRef:
    accession_number: str       # com hífens: 0001234567-25-000123
    cik: str
    form_type: str              # 13F-HR, 13F-HR/A, ...
    filed_date: str             # YYYY-MM-DD
    period_of_report: str       # YYYY-MM-DD
    primary_document: str       # nome do arquivo primário (geralmente primary_doc.xml)

    @property
    def acc_no_dashes(self) -> str:
        return self.accession_number.replace("-", "")

    @property
    def is_amendment(self) -> bool:
        return self.form_type.endswith("/A")


class EdgarClient:
    def __init__(
        self,
        user_agent: str = DEFAULT_USER_AGENT,
        cache_dir: Path | None = None,
        max_per_sec: float = 8.0,
    ):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept-Encoding": "gzip, deflate",
            "Host": "data.sec.gov",  # sobrescrito por request
        })
        self.limiter = RateLimiter(max_per_sec)
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _get(self, url: str, host: str | None = None) -> bytes:
        self.limiter.wait()
        headers = {}
        if host:
            headers["Host"] = host
        resp = self.session.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        return resp.content

    def submissions(self, cik: str) -> dict:
        """Retorna o feed JSON de submissões da entidade."""
        cik_padded = cik.zfill(10)
        url = f"{SEC_BASE_DATA}/submissions/CIK{cik_padded}.json"
        body = self._get(url, host="data.sec.gov")
        return json.loads(body)

    def list_13f_filings(self, cik: str, limit: int = 20) -> list[FilingRef]:
        """Lista filings 13F-HR (e amendments) mais recentes de uma entidade."""
        data = self.submissions(cik)
        recent = data.get("filings", {}).get("recent", {})
        forms = recent.get("form", [])
        accessions = recent.get("accessionNumber", [])
        filed = recent.get("filingDate", [])
        periods = recent.get("reportDate", [])
        prim_docs = recent.get("primaryDocument", [])

        out: list[FilingRef] = []
        for i, form in enumerate(forms):
            if not form.startswith("13F-HR"):
                continue
            out.append(FilingRef(
                accession_number=accessions[i],
                cik=cik,
                form_type=form,
                filed_date=filed[i],
                period_of_report=periods[i] if periods[i] else filed[i],
                primary_document=prim_docs[i],
            ))
            if len(out) >= limit:
                break
        return out

    def filing_index(self, ref: FilingRef) -> dict:
        """index.json do filing — lista todos os arquivos da pasta.

        A SEC às vezes devolve 404 no index.json de filings já publicados
        (intermitente ou persistente; visto em 11/2026). Nesse caso lê o
        '<accession>-index.htm' do mesmo filing, que responde, e monta a
        mesma estrutura {"directory": {"item": [{"name": ...}]}} com os
        arquivos da raiz da pasta.
        """
        base = f"{SEC_BASE_ARCHIVES}/edgar/data/{int(ref.cik)}/{ref.acc_no_dashes}"
        try:
            return json.loads(self._get(f"{base}/index.json", host="www.sec.gov"))
        except requests.HTTPError as e:
            if e.response is None or e.response.status_code != 404:
                raise
        html = self._get(
            f"{base}/{ref.accession_number}-index.htm", host="www.sec.gov",
        ).decode("utf-8", errors="replace")
        pattern = rf'href="/Archives/edgar/data/\d+/{ref.acc_no_dashes}/([^"/]+)"'
        names: list[str] = []
        for name in re.findall(pattern, html):
            if name not in names:
                names.append(name)
        return {"directory": {"item": [{"name": n} for n in names]}}

    def fetch_document(self, ref: FilingRef, filename: str) -> bytes:
        """Baixa um arquivo específico do filing, com cache em disco."""
        cache_path = None
        if self.cache_dir:
            cache_path = self.cache_dir / ref.acc_no_dashes / filename
            if cache_path.exists():
                return cache_path.read_bytes()

        url = f"{SEC_BASE_ARCHIVES}/edgar/data/{int(ref.cik)}/{ref.acc_no_dashes}/{filename}"
        body = self._get(url, host="www.sec.gov")

        if cache_path:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(body)
        return body

    def find_information_table(self, ref: FilingRef) -> str | None:
        """Localiza o arquivo da Information Table dentro do filing.

        A SEC não padroniza o nome — pode ser 'infotable.xml', '*_holding.xml',
        '*_table.xml', etc. Estratégia: pegar o índice, excluir o primary doc
        (comparação por basename, pois ref.primary_document pode vir com prefixo
        de path tipo 'xslForm13F_X02/primary_doc.xml'), e rankear os XMLs
        restantes por palavras-chave indicativas de InfoTable.
        """
        idx = self.filing_index(ref)
        items = idx.get("directory", {}).get("item", [])
        xml_files = [it["name"] for it in items if it["name"].lower().endswith(".xml")]

        # Basename do primary doc (tira qualquer prefixo de path).
        primary_basename = ref.primary_document.rsplit("/", 1)[-1]
        # Excluir também variantes XSL renderizadas do primary.
        excluded = {primary_basename.lower(), "primary_doc.xml"}
        candidates = [n for n in xml_files if n.lower() not in excluded]

        # Ranking: palavras-chave fortes de InfoTable.
        keywords = ("infotable", "info_table", "holding", "table", "info")

        def rank(name: str) -> tuple:
            low = name.lower()
            for i, kw in enumerate(keywords):
                if kw in low:
                    return (i, name)
            return (len(keywords), name)

        ranked = sorted(candidates, key=rank)
        return ranked[0] if ranked else None
