"""
Fonte 3 (fundo offshore) - BROKER via extrato de atividade estilo Interactive Brokers (CSV).

Arquivo esperado: <pasta>/<AAAA>/<conta>_<AAAAMMDD>.csv. Se o do dia não existir, usa o mais
recente <= data e informa a data efetiva (aparece no front).

É um CSV multi-seção: coluna 0 = nome da seção, coluna 1 = Header/Data/Total/SubTotal. Seções usadas:

    Financial Instrument Information   Symbol -> Security ID (ISIN)    ponte para o ADM
    Net Stock Position Summary         Net Shares por símbolo          quantidade líquida
    Open Positions (linhas Summary)    Close Price / Value             preço e financeiro
    Net Asset Value (linha Total)      Current Total                   PL do broker

O símbolo da corretora ("NOVA", "BRIXl") não bate com o ticker Bloomberg do ADM ("NOVA US",
"BRIX LN"), então este broker casa SÓ por ISIN (`casa_por_ticker = False`).
"""
from __future__ import annotations

import csv
import datetime as dt
import logging
from pathlib import Path

from ..config import Fundo
from ..modelos import BookBroker, PosicaoBroker
from ..normalizacao import norm_isin, to_float
from .base import FonteBroker

log = logging.getLogger(__name__)


def encontrar_csv(pasta: Path, conta: str, data: dt.date) -> tuple[Path | None, dt.date | None]:
    """Extrato do dia; se não houver, o mais recente <= data (procura no ano da data)."""
    dir_ano = Path(pasta) / f"{data:%Y}"
    exato = dir_ano / f"{conta}_{data:%Y%m%d}.csv"
    if exato.exists():
        return exato, data
    candidatos = []
    for p in dir_ano.glob(f"{conta}_*.csv"):
        try:
            d = dt.datetime.strptime(p.stem.split("_", 1)[1], "%Y%m%d").date()
        except (IndexError, ValueError):
            continue
        if d <= data:
            candidatos.append((d, p))
    if not candidatos:
        return None, None
    d, p = max(candidatos)
    return p, d


def ler_secoes(caminho: Path) -> dict[str, list[dict]]:
    """Agrupa as linhas 'Data' por seção, usando o 'Header' vigente (que pode se repetir)."""
    secoes: dict[str, dict] = {}
    with open(caminho, encoding="utf-8-sig", newline="") as fh:
        for partes in csv.reader(fh):
            if len(partes) < 2:
                continue
            sec, tipo = partes[0], partes[1]
            if tipo == "Header":
                secoes.setdefault(sec, {"header": None, "linhas": []})["header"] = partes[2:]
            elif tipo == "Data":
                s = secoes.get(sec)
                if not s or s["header"] is None:
                    continue
                cols, vals = s["header"], partes[2:]
                s["linhas"].append({c: (vals[i] if i < len(vals) else "") for i, c in enumerate(cols)})
    return {k: v["linhas"] for k, v in secoes.items()}


def parse_extrato(caminho: Path) -> dict:
    secoes = ler_secoes(caminho)

    simb_isin: dict[str, str] = {}
    for r in secoes.get("Financial Instrument Information", []):
        simb, isin = (r.get("Symbol") or "").strip(), norm_isin(r.get("Security ID"))
        if simb and isin:
            simb_isin[simb] = isin

    def resolver_isin(simb: str) -> str:
        if simb in simb_isin:
            return simb_isin[simb]
        # a corretora às vezes acrescenta sufixo de bolsa minúsculo (ex.: "BRIXl" para Londres)
        return simb_isin.get(simb.rstrip("l").rstrip("."), "")

    # chave: ISIN (ou "SYM:<símbolo>" se não resolveu). Símbolos com o mesmo ISIN são SOMADOS.
    posicoes: dict[str, PosicaoBroker] = {}

    def slot(simb: str) -> PosicaoBroker:
        isin = resolver_isin(simb)
        chave = isin or f"SYM:{simb}"
        return posicoes.setdefault(chave, PosicaoBroker(simbolo=simb, isin=isin, qtd=0.0))

    for r in secoes.get("Net Stock Position Summary", []):
        simb = (r.get("Symbol") or "").strip()
        if not simb:
            continue
        p = slot(simb)
        p.qtd += to_float(r.get("Net Shares"))
        p.custodia += to_float(r.get("Shares at IB"))
        p.tomado += to_float(r.get("Shares Borrowed"))
        p.doado += to_float(r.get("Shares Lent"))

    for r in secoes.get("Open Positions", []):
        if (r.get("DataDiscriminator") or "").strip() != "Summary":
            continue
        simb = (r.get("Symbol") or "").strip()
        if not simb:
            continue
        novo = (resolver_isin(simb) or f"SYM:{simb}") not in posicoes
        p = slot(simb)
        if novo:  # sem linha no resumo de posição: usa a quantidade de Open Positions
            p.qtd = to_float(r.get("Quantity"))
        p.moeda = (r.get("Currency") or "").strip()
        p.preco = to_float(r.get("Close Price"))
        p.valor += to_float(r.get("Value"))

    nav = None
    for r in secoes.get("Net Asset Value", []):
        if (r.get("Asset Class") or "").strip().lower() == "total":
            nav = to_float(r.get("Current Total"))
            break

    return {"posicoes": list(posicoes.values()), "simb_isin": simb_isin, "nav": nav}


class BrokerIbkrCsv(FonteBroker):
    tipo = "IBKR (extrato CSV)"
    casa_por_ticker = False

    def __init__(self, pasta: Path):
        self.pasta = Path(pasta)

    def posicoes(self, fundo: Fundo, data: dt.date) -> BookBroker:
        caminho, usada = encontrar_csv(self.pasta, fundo.conta_broker, data)
        if caminho is None:
            raise FileNotFoundError(f"extrato do broker não encontrado para a conta {fundo.conta_broker} "
                                    f"até {data:%Y-%m-%d}")
        ext = parse_extrato(caminho)
        avisos = [] if usada == data else [f"extrato do dia ausente: usando o de {usada:%Y-%m-%d}"]
        sem_isin = [p.simbolo for p in ext["posicoes"] if not p.isin]
        if sem_isin:
            avisos.append(f"símbolo(s) sem ISIN no extrato: {', '.join(sem_isin)}")
        log.info("%s %s: %d posições, NAV %s", self.tipo, caminho.name, len(ext["posicoes"]), ext["nav"])
        return BookBroker(tipo=self.tipo, posicoes=ext["posicoes"], casa_por_ticker=False, nav=ext["nav"],
                          origem=caminho.name, data_arquivo=usada, avisos=avisos)
