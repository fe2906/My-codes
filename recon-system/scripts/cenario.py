"""
Cenário SINTÉTICO de conciliação: três fundos fictícios, dois dias.

    2026-11-27 (sexta)    dia LIMPO: as três fontes batem (exceto ruído dentro da tolerância)
    2026-11-30 (segunda)  dia com QUEBRAS propositais, uma de cada tipo

Fundos
    ALFA    master local (BRL), broker via API (mock). Ações long/short, aluguel, garantia,
            futuros B3 e offshore, títulos públicos e cota do fundo offshore GLOBAL.
    BETA    fundo de ações local (BRL), broker via API (mock). Sempre limpo; tem posição que o
            sistema classifica como Swap e o administrador como ação (book configurável por fundo).
    GLOBAL  fundo offshore (USD), broker via extrato estilo IBKR. Tickers Bloomberg no ADM,
            símbolos da corretora no extrato: casamento só por ISIN.

Quebras do dia 2026-11-30
    ALFA  DUNA3   sistema com a compra do dia (trade date); ADM e broker só com o liquidado
          ECOS3   posição não carregada no sistema
          FARO4   boleta alocada no fundo errado: só no sistema
          GIRO3   broker já usa o ticker novo (GRVA3): casa por ISIN, NÃO é quebra
          HIDR3   desdobramento 2:1 processado no ADM e no broker, não no sistema
          IGUA3   sistema com preço de outra fonte: quantidade bate, financeiro não
          KAPA3   posição só no broker
          LUMA3   broker sem a posição
          WIN     futuro com quantidade diferente no sistema
    GLOBAL BRIX LN  sistema com preço em GBP, sem converter para USD (financeiro diverge)
          ECHO US  broker com quantidade menor
          GLOW US  ausente no ADM (sistema e broker têm): casa pelo ISIN do cadastro do sistema
          ZETA     só no broker
          QRTZ     só no broker e sem ISIN no extrato

Tudo aqui é inventado: tickers, ISINs (com dígito verificador válido, prefixo fictício "ZZ"
nos estrangeiros), quantidades, preços, fundos e contas.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "src"))

from recon.normalizacao import digito_isin  # noqa: E402

DATA_LIMPA = dt.date(2026, 11, 27)
DATA_QUEBRAS = dt.date(2026, 11, 30)
DATAS = (DATA_LIMPA, DATA_QUEBRAS)
USDBRL = {DATA_LIMPA: 5.3120, DATA_QUEBRAS: 5.3410}
FX_USD = {"USD": 1.0, "GBP": 1.27, "EUR": 1.08}   # moeda local -> USD (extrato do broker)

FERIADOS_2026 = [
    ("2026-01-01", "Confraternização Universal"), ("2026-02-16", "Carnaval"), ("2026-02-17", "Carnaval"),
    ("2026-04-03", "Paixão de Cristo"), ("2026-04-21", "Tiradentes"), ("2026-05-01", "Dia do Trabalho"),
    ("2026-06-04", "Corpus Christi"), ("2026-09-07", "Independência"), ("2026-10-12", "Nossa Senhora Aparecida"),
    ("2026-11-02", "Finados"), ("2026-11-15", "Proclamação da República"),
    ("2026-11-20", "Dia Nacional de Zumbi e da Consciência Negra"), ("2026-12-25", "Natal"),
    ("2027-01-01", "Confraternização Universal"),
]


def isin(base11: str) -> str:
    return base11 + digito_isin(base11)


def isin_b3(emissor: str, tipo: str = "ON") -> str:
    """Estrutura de ISIN de ação da B3: BR + emissor + AC + NOR/NPR + dígito."""
    return isin(f"BR{emissor}AC{'NOR' if tipo == 'ON' else 'NPR'}")


def isin_ext(pais: str, nome: str, seq: str = "001") -> str:
    return isin(f"{pais}ZZ{nome}{seq}")


# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Acao:
    adm: str | None            # codativo no XML (None = não aparece no ADM)
    sis: str | None            # produto no sistema (None = não aparece no sistema)
    brk: str | None            # símbolo no broker (None = não aparece no broker)
    isin: str
    qtd: tuple                 # (ADM, sistema, broker), com sinal
    preco: tuple               # (ADM, sistema), na moeda do fundo
    grupo: str = "Equity"      # grupo de ativo no sistema
    garantia: float = 0.0      # parte da qtd do ADM depositada em garantia
    doado: float = 0.0         # doado em aluguel (continua na custódia)
    tomado_novos: float = 0.0  # parte do tomado contratada no dia (o resto é da abertura)
    nome: str = ""
    moeda: str = "BRL"         # moeda de negociação (o extrato do broker reporta nela)
    pais: str = "Brazil"
    simbolo_fii: str | None = None   # símbolo na seção de instrumentos do extrato (None = brk; "" = ausente)


def A(adm, sis, brk, isin_, qtd, preco, **kw) -> Acao:
    q = qtd if isinstance(qtd, tuple) else (qtd, qtd, qtd)
    p = preco if isinstance(preco, tuple) else (preco, preco)
    return Acao(adm, sis, brk, isin_, q, p, **kw)


@dataclass(frozen=True)
class Futuro:
    ativo: str              # <ativo> do XML (raiz do contrato)
    serie: str
    vencimento: dt.date
    produto_sis: str        # ticker Bloomberg no sistema
    isin_adm: str
    isin_sis: str           # ISIN no cadastro de produtos do sistema ("" = sem cadastro)
    qtd: tuple              # (ADM, sistema), posição econômica com sinal
    ajuste: float           # ajuste do dia no ADM
    pl: float               # P&L do dia no sistema


@dataclass(frozen=True)
class Titulo:
    codativo: str
    isin: str
    fator: str              # fator de risco no sistema (LFT, LTN)
    vencimento: dt.date
    qtd: float
    pu: float
    delta_sis: float = 0.0  # diferença de marcação no sistema (ruído dentro da tolerância)

    @property
    def principal(self) -> float:
        return round(self.qtd * self.pu, 2)


@dataclass
class Carteira:
    acoes: list[Acao]
    futuros: list[Futuro] = field(default_factory=list)
    titulos: list[Titulo] = field(default_factory=list)
    caixa: float = 0.0
    provisoes: list[tuple[str, float]] = field(default_factory=list)  # (código, valor a pagar)


@dataclass(frozen=True)
class InfoFundo:
    chave: str
    nome: str
    arquivo_xml: str
    entidade: str
    conta: str
    moeda: str
    qtd_cotas: float
    grupos_acao: tuple = ("Equity",)


FUNDOS = {
    "ALFA": InfoFundo("ALFA", "FUNDO ALFA MASTER FIM", "FUNDO ALFA MASTER", "Alfa Master", "000001", "BRL",
                      41_250_000.0),
    "BETA": InfoFundo("BETA", "FUNDO BETA ACOES FIA", "FUNDO BETA ACOES", "Beta Acoes",
                      "000002", "BRL", 5_800_000.0, ("Equity", "Swap")),
    "GLOBAL": InfoFundo("GLOBAL", "GLOBAL OFFSHORE FUND", "GLOBAL OFFSHORE", "Global Offshore", "U9999001",
                        "USD", 4_100_000.0, ("Swap", "Equity")),
}
ISIN_COTA_GLOBAL = isin("KYZZGLOBL01")   # cota do GLOBAL dentro do ALFA (linha <cotas>)


# --------------------------------------------------------------------------------------------
def _alfa(data: dt.date) -> Carteira:
    b = {
        "ACME3": A("ACME3", "ACME3 BZ", "ACME3", isin_b3("ACME"), 120_000, 18.40),
        "BOLT4": A("BOLT4", "BOLT4 BZ Equity", "BOLT4", isin_b3("BOLT", "PN"), 85_000, 32.15, garantia=15_000),
        "CAFE3": A("CAFE3", "CAFE3 BZ", "CAFE3", isin_b3("CAFE"), -40_000, 12.70, tomado_novos=5_000),
        "DUNA3": A("DUNA3", "DUNA3 BZ", "DUNA3", isin_b3("DUNA"), 60_000, 45.90),
        "ECOS3": A("ECOS3", "ECOS3 BZ", "ECOS3", isin_b3("ECOS"), 30_000, 9.85),
        "GIRO3": A("GIRO3", "GIRO3 BZ", "GRVA3", isin_b3("GIRO"), 50_000, 14.20),
        "HIDR3": A("HIDR3", "HIDR3 BZ", "HIDR3", isin_b3("HIDR"), 100_000, 15.00),
        "IGUA3": A("IGUA3", "IGUA3 BZ", "IGUA3", isin_b3("IGUA"), 75_000, 28.40),
        "JADE3": A("JADE3", "JADE3 BZ", "JADE3", isin_b3("JADE"), 10_000, 51.20, doado=4_000),
        "LUMA3": A("LUMA3", "LUMA3 BZ", "LUMA3", isin_b3("LUMA"), 15_000, 22.75),
        # posição zerada no broker (vendida): ruído que o motor deve ignorar
        "VENT3": A(None, None, "VENT3", isin_b3("VENT"), (0, 0, 0), 10.00),
        # look-through do fundo offshore no sistema (grupo Swap): fora do book de ações do ALFA
        "NOVA LT": A(None, "NOVA US", None, isin_ext("US", "NOVA"), (0, 1_800, 0), (61.30, 61.30),
                     grupo="Swap", moeda="USD", pais="United States"),
    }
    futuros = [
        Futuro("DOL", "Z26", dt.date(2026, 12, 1), "UCZ6 Curncy", isin("BRBMFDOLZ26"), isin("BRBMFDOLZ26"),
               (-50, -50), -12_350.00, -11_980.00),
        Futuro("WIN", "Z26", dt.date(2026, 12, 16), "XBZ6 Index", isin("BRBMFWINZ26"), isin("BRBMFWINZ26"),
               (120, 120), 8_640.00, 8_500.00),
        # DI1: posição econômica +300 vira "V 300" no XML (convenção do DI1, ver adm_xml)
        Futuro("DI1", "F28", dt.date(2028, 1, 3), "ODF28 Comdty", isin("BRBMFDI1F28"), isin("BRBMFDI1F28"),
               (300, 300), -2_115.40, -2_090.00),
        # futuro offshore: ISIN no ADM, sem cadastro no sistema -> casa pelo radical (ES x ESZ6)
        Futuro("ES", "Z26", dt.date(2026, 12, 18), "ESZ6 Index", isin("USZZESZ2600"), "",
               (10, 10), 4_200.00, 4_150.00),
    ]
    titulos = [
        Titulo("210100", isin("BRSTNZZLFT1"), "LFT", dt.date(2029, 3, 1), 1_200, 17_850.123456),
        Titulo("100000", isin("BRSTNZZLTN2"), "LTN", dt.date(2027, 7, 1), 5_000, 912.345678, delta_sis=-0.40),
    ]
    if data == DATA_QUEBRAS:
        b["DUNA3"] = replace(b["DUNA3"], qtd=(60_000, 65_000, 60_000))
        b["ECOS3"] = replace(b["ECOS3"], sis=None)
        b["FARO4"] = A(None, "FARO4 BZ", None, isin_b3("FARO", "PN"), (0, 25_000, 0), 21.30)
        b["HIDR3"] = replace(b["HIDR3"], qtd=(200_000, 100_000, 200_000), preco=(7.50, 15.00))
        b["IGUA3"] = replace(b["IGUA3"], preco=(28.40, 28.04))
        b["KAPA3"] = A(None, None, "KAPA3", isin_b3("KAPA"), (0, 0, 3_000), 8.10)
        b["LUMA3"] = replace(b["LUMA3"], brk=None)
        futuros[1] = replace(futuros[1], qtd=(120, 100))
    return Carteira(list(b.values()), futuros, titulos, caixa=1_234_567.89,
                    provisoes=[("TXADM", 45_210.33), ("TXCUST", 3_120.50)])


def _beta(data: dt.date) -> Carteira:
    acoes = [
        A("MOLA3", "MOLA3 BZ", "MOLA3", isin_b3("MOLA"), 40_000, 33.80, grupo="Swap"),
        A("NIMB3", "NIMB3 BZ", "NIMB3", isin_b3("NIMB"), 90_000, 11.45),
        A("ORCA4", "ORCA4 BZ", "ORCA4", isin_b3("ORCA", "PN"), 55_000, 24.10),
        A("PUMA3", "PUMA3 BZ", "PUMA3", isin_b3("PUMA"), -20_000, 19.95),
    ]
    titulos = [Titulo("210100", isin("BRSTNZZLFT1"), "LFT", dt.date(2029, 3, 1), 150, 17_850.123456)]
    return Carteira(acoes, [], titulos, caixa=512_300.00, provisoes=[("TXADM", 6_850.00)])


def _global(data: dt.date) -> Carteira:
    us = {"moeda": "USD", "pais": "United States", "grupo": "Swap"}
    b = {
        "NOVA": A("NOVA US", "NOVA US", "NOVA", isin_ext("US", "NOVA"), 25_000, 61.30, nome="NOVA DYNAMICS INC", **us),
        # a corretora acrescenta "l" ao símbolo de Londres; a seção de instrumentos traz "BRIX"
        "BRIX": A("BRIX LN", "BRIX LN", "BRIXl", isin_ext("GB", "BRIX"), 40_000, 5.18, nome="BRIX MATERIALS PLC",
                  moeda="GBP", pais="United Kingdom", grupo="Swap", simbolo_fii="BRIX"),
        "CODA": A("CODA NA", "CODA NA", "CODA", isin_ext("NL", "CODA"), 12_000, 44.75, nome="CODA SYSTEMS NV",
                  moeda="EUR", pais="Netherlands", grupo="Swap"),
        "DELT": A("DELT US", "DELT US", "DELT", isin_ext("US", "DELT"), 8_000, 132.40, nome="DELTA ROBOTICS CORP", **us),
        "ECHO": A("ECHO US", "ECHO US", "ECHO", isin_ext("US", "ECHO"), 5_000, 27.60, nome="ECHO HEALTH INC", **us),
    }
    futuros = [Futuro("NQ", "Z26", dt.date(2026, 12, 18), "NQZ6 Index", "", "", (2, 2), 1_850.00, 1_790.00)]
    if data == DATA_QUEBRAS:
        b["BRIX"] = replace(b["BRIX"], preco=(5.18, 4.08))
        b["ECHO"] = replace(b["ECHO"], qtd=(5_000, 5_000, 4_000))
        b["GLOW"] = A(None, "GLOW US", "GLOW", isin_ext("US", "GLOW"), (0, 3_000, 3_000), 18.20,
                      nome="GLOW ENERGY INC", **us)
        b["ZETA"] = A(None, None, "ZETA", isin_ext("US", "ZETA"), (0, 0, 1_500), 9.90, nome="ZETA BIOTECH INC", **us)
        b["QRTZ"] = A(None, None, "QRTZ", isin_ext("US", "QRTZ"), (0, 0, 700), 14.05, nome="QUARTZ MINING CORP",
                      simbolo_fii="", **us)
    return Carteira(list(b.values()), futuros, [], caixa=2_150_000.00, provisoes=[("TXADM", 18_400.00)])


CARTEIRAS = {"ALFA": _alfa, "BETA": _beta, "GLOBAL": _global}


def carteira(chave: str, data: dt.date) -> Carteira:
    return CARTEIRAS[chave](data)


# --------------------------------------------------------------------------------------------
#  PL por fonte (coerente com as posições, para os KPIs e o cartão da cota offshore)
# --------------------------------------------------------------------------------------------
def valor_sistema(a: Acao, fundo: InfoFundo, data: dt.date) -> float:
    """Financeiro no sistema na moeda do fundo (look-through em USD convertido no fundo em BRL)."""
    v = a.qtd[1] * a.preco[1]
    if fundo.moeda == "BRL" and a.moeda == "USD":
        v *= USDBRL[data]
    return v


def pl_adm(chave: str, data: dt.date) -> float:
    c = carteira(chave, data)
    pl = sum(a.qtd[0] * a.preco[0] for a in c.acoes if a.adm)
    pl += sum(t.principal for t in c.titulos)
    pl += c.caixa - sum(v for _, v in c.provisoes)
    if chave == "ALFA":
        pl += valor_cota_global_adm(data)
    return round(pl, 2)


def pl_sistema(chave: str, data: dt.date) -> float:
    c, f = carteira(chave, data), FUNDOS[chave]
    pl = sum(valor_sistema(a, f, data) for a in c.acoes if a.sis and a.grupo in f.grupos_acao)
    pl += sum(t.principal + t.delta_sis for t in c.titulos)
    pl += c.caixa - sum(v for _, v in c.provisoes)
    if chave == "ALFA":
        pl += pl_sistema("GLOBAL", data) * USDBRL[data]
    return round(pl, 2)


def cota(pl: float, chave: str) -> float:
    return round(pl / FUNDOS[chave].qtd_cotas, 8)


def pu_cota_global_adm(data: dt.date) -> float:
    """PU (BRL) da cota do GLOBAL no XML do ALFA: cota do ADM do GLOBAL (USD) x USDBRL."""
    return round(cota(pl_adm("GLOBAL", data), "GLOBAL") * USDBRL[data], 8)


def valor_cota_global_adm(data: dt.date) -> float:
    return FUNDOS["GLOBAL"].qtd_cotas * pu_cota_global_adm(data)


def nav_broker(chave: str, data: dt.date) -> float:
    """PL no extrato do broker: posições do broker a preço do ADM + caixa - provisões."""
    c = carteira(chave, data)
    v = sum(a.qtd[2] * a.preco[0] for a in c.acoes if a.brk)
    return round(v + c.caixa - sum(x for _, x in c.provisoes), 2)
