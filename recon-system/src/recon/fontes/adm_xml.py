"""
Fonte 1 - ADMINISTRADOR: carteira diária no layout XML ANBIMA 4.01 (<arquivoposicao_4_01>).

Arquivo esperado: <raiz>/<AAAA>/<MM>/<AAAAMMDD> - <arquivo_xml>.xml

Convenção de sinal (long +, short -):

    <acoes>    classeoperacao  C   = comprado (long, +)
                               T/V = tomador / vendido (short, -)
                               D   = doador em aluguel: informativo, ignorado. A ação doada
                                     continua no nó C do fundo, então contá-la duplicaria.
               quantidade      qtdisponivel + qtgarantia (ação em garantia continua sendo do fundo)
    <futuros>  classeoperacao  V = vendido (-). O DI1 inverte o sinal mais uma vez: o contrato é
                               negociado em taxa, e comprar taxa equivale a vender PU.

Serve para fundo local (codativo = código B3, valores em BRL) e offshore (codativo = ticker
Bloomberg "NOVA US", valores em USD). O <isin> de cada ação é preservado: é a ponte com brokers
que identificam ativos só por ISIN.
"""
from __future__ import annotations

import datetime as dt
import logging
import xml.etree.ElementTree as ET
from pathlib import Path

from ..config import Fundo
from ..modelos import CabecalhoAdm, CarteiraAdm, LinhaAcao, LinhaCota, LinhaFuturo, LinhaTitulo
from ..normalizacao import isin_valido, norm_isin, radical_futuro, to_float
from .base import FonteAdministrador

log = logging.getLogger(__name__)


def caminho_xml(raiz: Path, arquivo_xml: str, data: dt.date) -> Path:
    return Path(raiz) / f"{data:%Y}" / f"{data:%m}" / f"{data:%Y%m%d} - {arquivo_xml}.xml"


def _txt(no, tag: str, padrao: str = "") -> str:
    el = no.find(tag) if no is not None else None
    if el is None or el.text is None:
        return padrao
    return el.text.strip()


def _isin(no, contexto: str) -> str:
    isin = norm_isin(_txt(no, "isin"))
    if isin and not isin_valido(isin):
        log.warning("ISIN com dígito verificador inválido em %s: %s", contexto, isin)
    return isin


def parse_xml(caminho: Path) -> CarteiraAdm:
    caminho = Path(caminho)
    if not caminho.exists():
        raise FileNotFoundError(f"carteira XML do administrador não encontrada: {caminho.name}")
    raiz = ET.fromstring(caminho.read_bytes())
    fundo = raiz.find("fundo")
    if fundo is None:
        raise ValueError(f"XML sem nó <fundo>: {caminho.name}")
    hdr = fundo.find("header")
    if hdr is None:
        raise ValueError(f"XML sem nó <header>: {caminho.name}")

    cart = CarteiraAdm(
        cabecalho=CabecalhoAdm(
            nome=_txt(hdr, "nome"),
            cnpj=_txt(hdr, "cnpj"),
            data_posicao=_txt(hdr, "dtposicao"),
            valor_cota=to_float(_txt(hdr, "valorcota")),
            qtd_cotas=to_float(_txt(hdr, "quantidade")),
            pl=to_float(_txt(hdr, "patliq")),
            valor_ativos=to_float(_txt(hdr, "valorativos")),
        ),
        origem=str(caminho),
    )

    for no in fundo:
        tag = no.tag
        if tag == "acoes":
            classe = _txt(no, "classeoperacao", "C").upper()
            if classe == "D":
                continue
            qtd = to_float(_txt(no, "qtdisponivel")) + to_float(_txt(no, "qtgarantia"))
            preco = to_float(_txt(no, "puposicao"))
            qtd *= -1.0 if classe in ("T", "V") else 1.0
            codigo = _txt(no, "codativo")
            cart.acoes.append(LinhaAcao(ticker=codigo, isin=_isin(no, codigo), qtd=qtd,
                                        preco=preco, valor=preco * qtd))
        elif tag == "futuros":
            ativo = _txt(no, "ativo")
            serie = _txt(no, "serie")
            qtd = to_float(_txt(no, "quantidade"))
            if _txt(no, "classeoperacao", "C").upper() == "V":
                qtd = -qtd
            if ativo[:3].upper() == "DI1":
                qtd = -qtd
            cart.futuros.append(LinhaFuturo(
                codigo=f"{ativo} {serie}".strip(), radical=radical_futuro(ativo),
                isin=_isin(no, ativo), qtd=qtd, valor=to_float(_txt(no, "vlajuste"))))
        elif tag == "titpublico":
            codigo = _txt(no, "codativo")
            cart.titulos.append(LinhaTitulo(
                codigo=codigo, isin=_isin(no, codigo),
                qtd=to_float(_txt(no, "qtdisponivel")) + to_float(_txt(no, "qtgarantia")),
                valor=to_float(_txt(no, "principal"))))
        elif tag == "cotas":
            qtd = to_float(_txt(no, "qtdisponivel")) + to_float(_txt(no, "qtgarantia"))
            pu = to_float(_txt(no, "puposicao"))
            # aqui o ISIN cru é mantido: o do fundo offshore pode vir mascarado e ainda assim
            # identificar a linha (a config diz qual ISIN procurar)
            cart.cotas.append(LinhaCota(isin=_txt(no, "isin").upper(), qtd=qtd, pu=pu, valor=qtd * pu))
        elif tag == "caixa":
            cart.caixa += to_float(_txt(no, "saldo"))
        elif tag == "provisao":
            cart.provisoes.append({"codprov": _txt(no, "codprov"), "credeb": _txt(no, "credeb"),
                                   "valor": to_float(_txt(no, "valor"))})
    log.info("ADM %s: %d ações, %d futuros, %d títulos", caminho.name, len(cart.acoes),
             len(cart.futuros), len(cart.titulos))
    return cart


class AdmXmlAnbima(FonteAdministrador):
    def __init__(self, raiz: Path):
        self.raiz = Path(raiz)

    def carregar(self, fundo: Fundo, data: dt.date) -> CarteiraAdm:
        return parse_xml(caminho_xml(self.raiz, fundo.arquivo_xml, data))
