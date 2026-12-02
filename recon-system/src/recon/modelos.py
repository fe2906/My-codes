"""
Modelos normalizados que os adapters entregam ao motor.

Toda quantidade já vem com SINAL econômico (long +, short -), na unidade de negociação do ativo.
Cada adapter é responsável por traduzir a convenção da sua fonte para este formato; o motor de
conciliação não conhece XML, SQL nem CSV.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field


@dataclass
class LinhaAcao:
    ticker: str          # como veio na fonte (o motor normaliza)
    isin: str
    qtd: float
    preco: float
    valor: float         # financeiro com sinal, na moeda do fundo


@dataclass
class LinhaFuturo:
    codigo: str          # rótulo legível (ex.: "DOL Z26", "UCZ6 Curncy")
    radical: str         # raiz do contrato (ex.: "DOL", "ES")
    isin: str
    qtd: float
    valor: float         # ADM: ajuste do dia | sistema: P&L. Conceitos diferentes: só informativo


@dataclass
class LinhaTitulo:
    codigo: str
    isin: str
    qtd: float
    valor: float


@dataclass
class LinhaCota:
    isin: str
    qtd: float
    pu: float
    valor: float


@dataclass
class CabecalhoAdm:
    nome: str
    cnpj: str
    data_posicao: str
    valor_cota: float
    qtd_cotas: float
    pl: float
    valor_ativos: float


@dataclass
class CarteiraAdm:
    cabecalho: CabecalhoAdm
    acoes: list[LinhaAcao] = field(default_factory=list)
    futuros: list[LinhaFuturo] = field(default_factory=list)
    titulos: list[LinhaTitulo] = field(default_factory=list)
    cotas: list[LinhaCota] = field(default_factory=list)
    caixa: float = 0.0
    provisoes: list[dict] = field(default_factory=list)
    origem: str = ""

    def valor_cotas(self, isin: str) -> float:
        return sum(c.valor for c in self.cotas if c.isin == isin)


@dataclass
class CarteiraSistema:
    acoes: list[LinhaAcao] = field(default_factory=list)
    futuros: list[LinhaFuturo] = field(default_factory=list)
    titulos: list[LinhaTitulo] = field(default_factory=list)


@dataclass
class Nav:
    cota: float | None = None
    pl: float | None = None


@dataclass
class PosicaoBroker:
    simbolo: str
    isin: str
    qtd: float                 # posição econômica líquida (long +, short -)
    custodia: float = 0.0      # ações em custódia (inclui as doadas em aluguel)
    tomado: float = 0.0        # tomado em aluguel (vendido a descoberto)
    doado: float = 0.0         # doado em aluguel (continua sendo do fundo)
    preco: float = 0.0
    valor: float = 0.0
    moeda: str = ""


@dataclass
class BookBroker:
    tipo: str                              # rótulo exibido no front
    posicoes: list[PosicaoBroker]
    casa_por_ticker: bool                  # False = só ISIN (símbolo próprio da corretora)
    nav: float | None = None
    origem: str = ""                       # arquivo/endpoint de onde veio
    data_arquivo: dt.date | None = None    # data efetiva da posição (pode ser < data pedida)
    avisos: list[str] = field(default_factory=list)
