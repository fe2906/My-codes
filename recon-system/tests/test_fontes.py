"""Adapters: cada fonte traduz a sua convenção para o modelo comum (sinal, ISIN, aluguel...)."""
import datetime as dt
import json

import pytest

import cenario
from recon.calendario import Calendario
from recon.config import BrokerRestCfg, ErroConfig, carregar_config
from recon.fontes.adm_xml import caminho_xml, parse_xml
from recon.fontes.broker_api import BrokerApiMock, BrokerApiRest, montar_book
from recon.fontes.broker_ibkr_csv import encontrar_csv, parse_extrato
from recon.fontes.sistema_sqlite import SistemaSQLite

D = cenario.DATA_QUEBRAS


# ---------------------------------------------------------------- administrador (XML ANBIMA)
@pytest.fixture(scope="module")
def adm_alfa(config):
    return parse_xml(caminho_xml(config.caminhos.carteiras_xml, "FUNDO ALFA MASTER", D))


def test_xml_sinal_e_garantia(adm_alfa):
    acoes = {a.ticker: a for a in adm_alfa.acoes}
    assert acoes["CAFE3"].qtd == -40_000                  # classe T = short
    assert acoes["BOLT4"].qtd == 85_000                   # qtdisponivel + qtgarantia
    assert acoes["ACME3"].valor == pytest.approx(120_000 * 18.40)


def test_xml_ignora_no_de_aluguel_doado(adm_alfa):
    jade = [a for a in adm_alfa.acoes if a.ticker == "JADE3"]
    assert len(jade) == 1 and jade[0].qtd == 10_000       # o nó D não soma de novo


def test_xml_futuros_convencao_di1(adm_alfa):
    fut = {f.codigo: f for f in adm_alfa.futuros}
    assert fut["DOL Z26"].qtd == -50                      # V = vendido
    assert fut["DI1 F28"].qtd == 300                      # "V 300" no XML, invertido de novo pelo DI1
    assert fut["ES Z26"].radical == "ES"


def test_xml_cabecalho_caixa_e_cotas(adm_alfa):
    assert adm_alfa.cabecalho.pl == pytest.approx(cenario.pl_adm("ALFA", D))
    assert adm_alfa.caixa == pytest.approx(1_234_567.89)
    assert adm_alfa.valor_cotas(cenario.ISIN_COTA_GLOBAL) > 0


def test_xml_ausente(config):
    with pytest.raises(FileNotFoundError):
        parse_xml(caminho_xml(config.caminhos.carteiras_xml, "FUNDO ALFA MASTER", dt.date(2026, 1, 5)))


# ---------------------------------------------------------------- sistema interno (SQLite)
def test_sistema_filtra_grupos_e_traz_isin(config):
    sis = SistemaSQLite(config.caminhos.banco_sqlite)
    alfa = sis.posicoes(config.fundo("ALFA"), D)
    produtos = {a.ticker: a for a in alfa.acoes}
    assert "NOVA US" not in produtos                      # look-through (Swap) fora do book do ALFA
    assert produtos["BOLT4 BZ Equity"].isin == cenario.isin_b3("BOLT", "PN")
    beta = {a.ticker for a in sis.posicoes(config.fundo("BETA"), D).acoes}
    assert "MOLA3 BZ" in beta                             # BETA conta Swap como ação


def test_sistema_nav_fx_feriados(config):
    sis = SistemaSQLite(config.caminhos.banco_sqlite)
    assert sis.nav("Alfa Master", D).pl == pytest.approx(cenario.pl_sistema("ALFA", D))
    assert sis.nav("Inexistente", D).pl is None
    assert sis.fx_usdbrl(D) == pytest.approx(cenario.USDBRL[D])
    assert dt.date(2026, 11, 20) in sis.feriados()


def test_sistema_somente_leitura(config):
    sis = SistemaSQLite(config.caminhos.banco_sqlite)
    with sis._conectar() as cn, pytest.raises(Exception):
        cn.execute("DELETE FROM posicao")


# ---------------------------------------------------------------- broker via API
def test_montar_book_custodia_menos_tomado():
    custodia = [{"symbol": "AAA3", "isin": "", "qtd_d0": 1_000}, {"symbol": "BBB3", "qtd_d0": 500}]
    aluguel = [{"symbol": "AAA3", "doado_abertura": 300},                       # doado continua nosso
               {"symbol": "CCC3", "tomado_abertura": 200, "tomado_novos": 50}]  # short
    book = {p.simbolo: p for p in montar_book(custodia, aluguel)}
    assert book["AAA3"].qtd == 1_000 and book["AAA3"].doado == 300
    assert book["CCC3"].qtd == -250


def test_broker_mock_le_resposta_gravada(config):
    book = BrokerApiMock(config.caminhos.broker_api_mock).posicoes(config.fundo("ALFA"), D)
    pos = {p.simbolo: p for p in book.posicoes}
    assert book.casa_por_ticker
    assert pos["CAFE3"].qtd == -40_000 and pos["JADE3"].qtd == 10_000
    with pytest.raises(FileNotFoundError):
        BrokerApiMock(config.caminhos.broker_api_mock).posicoes(config.fundo("ALFA"), dt.date(2026, 1, 5))


class TransporteFalso:
    """Simula a API: paginação e, opcionalmente, 400 quando há ref_date. Sem rede."""

    def __init__(self, registros, rejeita_data=False, por_pagina=2):
        self.registros, self.rejeita_data, self.por_pagina = registros, rejeita_data, por_pagina
        self.chamadas = []

    def __call__(self, url, headers, timeout):
        self.chamadas.append((url, headers))
        if self.rejeita_data and "ref_date=" in url:
            return 400, '{"erro": "sem historico"}'
        pagina = int(url.split("page=")[1].split("&")[0])
        ini = (pagina - 1) * self.por_pagina
        return 200, json.dumps({"positions": self.registros[ini:ini + self.por_pagina]})


@pytest.fixture
def credenciais_falsas(monkeypatch):
    monkeypatch.setenv("RECON_BROKER_URL", "https://broker.invalid/api")
    monkeypatch.setenv("RECON_BROKER_TOKEN", "token-de-teste")


def test_rest_pagina_e_autentica(config, credenciais_falsas):
    regs = [{"symbol": f"S{i}", "qtd_d0": i} for i in range(1, 6)]
    t = TransporteFalso(regs)
    rest = BrokerApiRest(BrokerRestCfg(itens_por_pagina=2), transporte=t)
    book = rest.posicoes(config.fundo("ALFA"), D)
    assert len(book.posicoes) == 5
    assert all(h["Authorization"] == "Bearer token-de-teste" for _, h in t.chamadas)
    assert all(u.startswith("https://broker.invalid/api/positions/") for u, _ in t.chamadas)


def test_rest_sem_historico_falha_por_padrao(config, credenciais_falsas):
    rest = BrokerApiRest(BrokerRestCfg(), transporte=TransporteFalso([], rejeita_data=True))
    with pytest.raises(RuntimeError, match="sem posição histórica"):
        rest.posicoes(config.fundo("ALFA"), D)


def test_rest_posicao_corrente_so_com_aviso(config, credenciais_falsas):
    t = TransporteFalso([{"symbol": "AAA3", "qtd_d0": 10}], rejeita_data=True)
    rest = BrokerApiRest(BrokerRestCfg(aceitar_posicao_corrente=True), transporte=t)
    book = rest.posicoes(config.fundo("ALFA"), D)
    assert book.avisos and "CORRENTE" in book.avisos[0]
    assert book.data_arquivo is None


def test_rest_exige_variaveis_de_ambiente(config, monkeypatch):
    monkeypatch.delenv("RECON_BROKER_URL", raising=False)
    monkeypatch.delenv("RECON_BROKER_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="RECON_BROKER_TOKEN"):
        BrokerApiRest(BrokerRestCfg(), transporte=TransporteFalso([])).posicoes(config.fundo("ALFA"), D)


# ---------------------------------------------------------------- extrato estilo IBKR
def test_extrato_isin_sufixo_e_nav(config):
    caminho, _ = encontrar_csv(config.caminhos.extratos_ibkr, "U9999001", D)
    ext = parse_extrato(caminho)
    pos = {p.simbolo: p for p in ext["posicoes"]}
    assert pos["BRIXl"].isin == cenario.isin_ext("GB", "BRIX")     # "BRIXl" resolvido via "BRIX"
    assert pos["QRTZ"].isin == ""                                  # sem linha de instrumento
    assert ext["nav"] == pytest.approx(cenario.nav_broker("GLOBAL", D))


def test_extrato_soma_simbolos_com_mesmo_isin(tmp_path):
    arq = tmp_path / "x.csv"
    arq.write_text(
        "Net Stock Position Summary,Header,Asset Category,Currency,Symbol,Description,Shares at IB,"
        "Shares Borrowed,Shares Lent,Net Shares\n"
        "Net Stock Position Summary,Data,Stocks,USD,AAA,A,100,0,0,100\n"
        "Net Stock Position Summary,Data,Stocks,USD,AAAz,A,50,0,0,\"1,050\"\n"
        "Financial Instrument Information,Header,Asset Category,Symbol,Description,Conid,Security ID\n"
        "Financial Instrument Information,Data,Stocks,AAA,A,1,US0378331005\n"
        "Financial Instrument Information,Data,Stocks,AAAz,A,2,US0378331005\n", encoding="utf-8")
    pos = parse_extrato(arq)["posicoes"]
    assert len(pos) == 1 and pos[0].qtd == 1_150                   # somado, e "1,050" lido como 1050


def test_extrato_usa_o_mais_recente_anterior(config):
    caminho, usada = encontrar_csv(config.caminhos.extratos_ibkr, "U9999001", dt.date(2026, 11, 29))
    assert usada == cenario.DATA_LIMPA and caminho.name.endswith("20261127.csv")
    assert encontrar_csv(config.caminhos.extratos_ibkr, "U9999001", dt.date(2026, 11, 1)) == (None, None)


# ---------------------------------------------------------------- calendário e config
def test_calendario_pula_feriado_e_fim_de_semana():
    cal = Calendario([dt.date(2026, 11, 20)])
    assert cal.d_menos_1(dt.date(2026, 11, 23)) == dt.date(2026, 11, 19)   # seg -> pula sex feriado
    assert cal.d_menos_1(dt.date(2026, 11, 30)) == dt.date(2026, 11, 27)


def test_calendario_degrada_sem_feriados():
    def falha():
        raise ConnectionError("banco fora")
    assert Calendario(falha).d_menos_1(dt.date(2026, 11, 23)) == dt.date(2026, 11, 20)


def test_config_rejeita_chave_desconhecida(tmp_path, ambiente):
    texto = ambiente.read_text(encoding="utf-8").replace("tolerancias:", "tolerancias:\n  quantidad: 1")
    arq = tmp_path / "ruim.yaml"
    arq.write_text(texto, encoding="utf-8")
    with pytest.raises(ErroConfig, match="quantidad"):
        carregar_config(arq)
