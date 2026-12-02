"""Regras de casamento contra o cenário sintético: cada quebra proposital tem um teste."""
import pytest

import cenario
from conftest import linhas
from recon.config import Tolerancias
from recon.modelos import BookBroker, CabecalhoAdm, CarteiraAdm, CarteiraSistema, LinhaAcao, LinhaFuturo, PosicaoBroker
from recon.motor import bloco_acoes, bloco_futuros


# ---------------------------------------------------------------- dia limpo
@pytest.mark.parametrize("fundo", ["ALFA", "BETA", "GLOBAL"])
def test_dia_limpo_sem_divergencias(conciliador, fundo):
    r = conciliador.conciliar(fundo, cenario.DATA_LIMPA)
    assert r["n_diff_total"] == 0 and r["overall"] == "ok" and not r["errors"]
    assert all(r["sources"][f]["ok"] for f in ("adm", "system", "broker"))
    assert abs(r["kpis"]["diff_pl"]) <= 1.0          # só o ruído de marcação dentro da tolerância


# ---------------------------------------------------------------- ALFA (broker via API)
def test_alfa_contagem(quebras):
    r = quebras["ALFA"]
    assert {c["key"]: c["n_diff"] for c in r["classes"]} == {"acoes": 7, "futuros": 1, "titulos": 0}


@pytest.mark.parametrize("ativo,status,trecho", [
    ("DUNA3", "bad", "qtd ADM x sistema diverge"),
    ("ECOS3", "bad", "ausente no sistema"),
    ("FARO4", "bad", "só no sistema"),
    ("HIDR3", "bad", "razão 2:1"),
    ("IGUA3", "warn", "preço/financeiro"),
    ("KAPA3", "bad", "só no broker"),
    ("LUMA3", "bad", "ausente no broker"),
    ("GIRO3", "ok", "casado por ISIN (broker: GRVA3)"),
    ("JADE3", "ok", ""),
    ("CAFE3", "ok", ""),
    ("BOLT4", "ok", ""),
])
def test_alfa_quebras(quebras, ativo, status, trecho):
    r = linhas(quebras["ALFA"], "acoes")[ativo]
    assert r["status"] == status
    assert trecho in r["motivo"]


def test_alfa_ticker_trocado_nao_duplica(quebras):
    """Regressão: o broker com ticker novo casava por ISIN E aparecia de novo como 'só no broker'."""
    acoes = linhas(quebras["ALFA"], "acoes")
    assert "GRVA3" not in acoes and acoes["GIRO3"]["qty_brk"] == 50_000


def test_alfa_ausente_no_broker_vira_zero(quebras):
    """Regressão: broker carregado sem o ativo dava qty_brk None e a linha passava como OK."""
    r = linhas(quebras["ALFA"], "acoes")["LUMA3"]
    assert r["qty_brk"] == 0 and r["diff_qty_brk"] == 15_000


def test_alfa_filtros_e_ruido(quebras):
    acoes = linhas(quebras["ALFA"], "acoes")
    assert "NOVA US" not in acoes        # grupo Swap fora do book do ALFA
    assert "VENT3" not in acoes          # zerado em todas as fontes


def test_alfa_futuros(quebras):
    fut = linhas(quebras["ALFA"], "futuros")
    assert fut["WIN Z26"]["status"] == "bad" and fut["WIN Z26"]["diff_qty_sis"] == 20
    assert fut["DI1 F28"]["status"] == "ok"
    # regressão: ADM com ISIN x sistema sem ISIN, casados pelo radical (ES x ESZ6 Index)
    assert fut["ES Z26"]["status"] == "ok" and "radical" in fut["ES Z26"]["motivo"]
    assert "ESZ6 Index" not in fut


def test_alfa_cota_offshore_e_kpis(quebras):
    r = quebras["ALFA"]
    cartao = next(s for s in r["summary"] if s["label"].startswith("Cota offshore"))
    assert cartao["status"] == "bad"     # o NAV do GLOBAL no sistema carrega as quebras do GLOBAL
    assert r["kpis"]["diff_pl"] == pytest.approx(cenario.pl_adm("ALFA", cenario.DATA_QUEBRAS)
                                                 - cenario.pl_sistema("ALFA", cenario.DATA_QUEBRAS))


# ---------------------------------------------------------------- GLOBAL (extrato estilo IBKR)
@pytest.mark.parametrize("ativo,status,trecho", [
    ("BRIX LN", "warn", "preço/financeiro"),
    ("ECHO US", "bad", "qtd ADM x broker diverge"),
    ("GLOW US", "bad", "ausente no ADM"),
    ("ZETA", "bad", "só no broker"),
    ("QRTZ", "bad", "sem ISIN"),
    ("NOVA US", "ok", ""),
])
def test_global_quebras(quebras, ativo, status, trecho):
    r = linhas(quebras["GLOBAL"], "acoes")[ativo]
    assert r["status"] == status and trecho in r["motivo"]


def test_global_ausente_no_adm_vira_uma_linha(quebras):
    """Regressão: sem ISIN do ADM, sistema e broker viravam duas linhas separadas."""
    acoes = linhas(quebras["GLOBAL"], "acoes")
    assert acoes["GLOW US"]["qty_sis"] == 3_000 and acoes["GLOW US"]["qty_brk"] == 3_000
    assert "GLOW" not in acoes


def test_global_sem_titulos_e_nav_do_broker(quebras):
    r = quebras["GLOBAL"]
    assert [c["key"] for c in r["classes"]] == ["acoes", "futuros"]
    assert r["kpis"]["pl_broker"] == pytest.approx(cenario.nav_broker("GLOBAL", cenario.DATA_QUEBRAS))
    assert linhas(r, "futuros")["NQ Z26"]["status"] == "ok"   # sem ISIN dos dois lados: radical NQ


def test_beta_sempre_limpo(quebras):
    assert quebras["BETA"]["n_diff_total"] == 0


# ---------------------------------------------------------------- unidades do motor
TOL = Tolerancias()
CAB = CabecalhoAdm("X", "", "", 1.0, 1.0, 1.0, 1.0)


def test_broker_que_so_casa_por_isin_sem_isin_fica_ambar():
    adm = CarteiraAdm(CAB, acoes=[LinhaAcao("AAA US", "", 100, 10.0, 1_000.0)])
    sis = CarteiraSistema(acoes=[LinhaAcao("AAA US", "", 100, 10.0, 1_000.0)])
    book = BookBroker("IBKR", [PosicaoBroker("AAA", "US0378331005", 100)], casa_por_ticker=False)
    bloco = bloco_acoes(adm, sis, book, TOL)
    por_ativo = {r["ativo"]: r for r in bloco["rows"]}
    assert por_ativo["AAA US"]["status"] == "warn" and por_ativo["AAA US"]["qty_brk"] is None
    assert por_ativo["AAA"]["motivo"] == "só no broker"


def test_tolerancia_de_valor():
    adm = CarteiraAdm(CAB, acoes=[LinhaAcao("AAA3", "", 100, 10.0, 1_000.0)])
    sis = CarteiraSistema(acoes=[LinhaAcao("AAA3 BZ", "", 100, 10.009, 1_000.9)])
    assert bloco_acoes(adm, sis, None, TOL)["rows"][0]["status"] == "ok"      # 0,90 < max(1; 0,1%)
    sis.acoes[0].valor = 1_002.0
    assert bloco_acoes(adm, sis, None, TOL)["rows"][0]["status"] == "warn"


def test_futuro_com_isin_nao_casa_com_outro_vencimento():
    adm = CarteiraAdm(CAB, futuros=[LinhaFuturo("DOL Z26", "DOL", "BRBMFDOLZ268", 10, 0.0)])
    # mesmo radical, ISIN diferente = outro vencimento: não pode casar pelo radical
    sis = CarteiraSistema(futuros=[LinhaFuturo("DOLF27", "DOL", "BRBMFDOLF276", 10, 0.0)])
    rows = bloco_futuros(adm, sis, TOL)["rows"]
    assert len(rows) == 2 and all(r["status"] == "bad" for r in rows)
