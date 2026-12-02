"""Funções pequenas e puras usadas por vários módulos (CNPJ, tickers, meses, leitura dos CSVs da CVM)."""
from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

# Ticker B3: 4 letras + 1 ou 2 dígitos (PETR4, TAEE11, AAPL34)
PADRAO_B3 = re.compile(r"^[A-Z]{4}\d{1,2}$")
# Ticker no exterior já normalizado: SÍMBOLO + espaço + país de 2 letras (ex.: "AAPL US", "RIO LN")
PADRAO_EXTERIOR = re.compile(r"^(?=[A-Z0-9.\-/]*[A-Z])[A-Z0-9.\-/]{1,12} [A-Z]{2}$")


def normalizar_cnpj(valor) -> str:
    """Só os dígitos, com zeros à esquerda (14). Vazio quando não há dígito ou o CNPJ é todo zero."""
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return ""
    digitos = "".join(ch for ch in str(valor) if ch.isdigit())
    if not digitos or set(digitos) == {"0"}:
        return ""
    return digitos.zfill(14)


def eh_ticker_b3(codigo) -> bool:
    return isinstance(codigo, str) and bool(PADRAO_B3.match(codigo.strip().upper()))


def eh_ticker_exterior(codigo) -> bool:
    return isinstance(codigo, str) and bool(PADRAO_EXTERIOR.match(codigo.strip().upper()))


def normalizar_ticker_exterior(codigo, pais_cvm, paises: dict[str, str], equivalencias: dict[str, str]) -> str:
    """Leva o código de um ativo no exterior (bloco 7 da CDA) para o formato "SÍMBOLO PAÍS".

    A CDA traz o código como o gestor informou: "AAPL US", "HSY UN" (bolsa específica) ou só "QCOM".
    - bolsa específica vira o país (UN/UW/UQ... -> US), unificando o mesmo ativo entre fundos;
    - símbolo sem país recebe o país da coluna CD_PAIS (USA -> US), quando mapeado.
    Devolve "" se o código não parecer um ticker.
    """
    if not isinstance(codigo, str):
        return ""
    partes = codigo.strip().upper().split()
    if len(partes) == 1:
        pais = paises.get(str(pais_cvm).strip().upper()) if isinstance(pais_cvm, str) else None
        if not pais:
            return ""
        partes.append(pais)
    if len(partes) != 2:
        return ""
    simbolo, pais = partes
    pais = equivalencias.get(pais, pais)
    t = f"{simbolo} {pais}"
    return t if eh_ticker_exterior(t) else ""


def meses_ate(fim: date, n: int) -> list[str]:
    """Os `n` meses (AAAAMM) que terminam no mês de `fim`, em ordem crescente."""
    ano, mes = fim.year, fim.month
    saida = []
    for _ in range(n):
        saida.append(f"{ano:04d}{mes:02d}")
        mes -= 1
        if mes == 0:
            ano, mes = ano - 1, 12
    return saida[::-1]


def ler_csv_cvm(caminho: Path | str, colunas: set[str] | None = None) -> pd.DataFrame:
    """Lê um CSV da CVM (';', latin1) como texto. Linhas malformadas são descartadas.

    Usa o parser C (rápido); se ele falhar (aspas quebradas, por exemplo), tenta o parser python.
    """
    kw = dict(sep=";", encoding="latin1", dtype=str, on_bad_lines="skip",
              usecols=(lambda c: c in colunas) if colunas else None)
    try:
        return pd.read_csv(caminho, **kw)
    except pd.errors.EmptyDataError:
        log.warning("arquivo vazio: %s", Path(caminho).name)
        return pd.DataFrame()
    except (pd.errors.ParserError, UnicodeDecodeError) as e:
        log.warning("parser C falhou em %s (%s); usando o parser python", Path(caminho).name, e)
        return pd.read_csv(caminho, engine="python", **kw)


def coluna_cnpj(df: pd.DataFrame) -> str | None:
    """Nome da coluna de CNPJ do fundo/classe (mudou com a Resolução CVM 175)."""
    for c in ("CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO"):
        if c in df.columns:
            return c
    return None


def gravar_atomico(destino: Path, conteudo: bytes) -> None:
    """Grava em arquivo temporário e renomeia: uma queda no meio não deixa arquivo truncado no lugar."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=destino.parent, prefix=destino.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(conteudo)
        os.replace(tmp, destino)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
