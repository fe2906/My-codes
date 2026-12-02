import pandas as pd
import pytest

from cvm_holdings.carteiras import carregar_blc4, filtrar_ativos, resolver_fic
from cvm_holdings.config import CarteirasCfg
from cvm_holdings.cotas import escolher_subclasse

DT = pd.Timestamp("2025-03-31")


def _diretas(linhas):
    return pd.DataFrame([{"CNPJ_norm": c, "DT_COMPTC": DT, "CD_ATIVO": t, "DS_ATIVO": t, "QT_POS_FINAL": v,
                          "VL_MERC_POS_FINAL": v, "origem": "BLC_4"} for c, t, v in linhas])


def _arestas(linhas):
    return pd.DataFrame([{"CNPJ_norm": c, "DT_COMPTC": DT, "CNPJ_sub": s, "NM_sub": s, "VL_MERC_POS_FINAL": v}
                         for c, s, v in linhas], columns=["CNPJ_norm", "DT_COMPTC", "CNPJ_sub", "NM_sub",
                                                          "VL_MERC_POS_FINAL"])


def _pl(linhas):
    return pd.DataFrame([{"CNPJ_norm": c, "DT_COMPTC": DT, "VL_PATRIM_LIQ": v} for c, v in linhas])


def _pesos(df, fundo):
    sub = df[df["CNPJ_norm"] == fundo].set_index("CD_ATIVO")["VL_MERC_POS_FINAL"]
    return sub / sub.sum(), sub


def test_fic_com_dois_fundos_de_tamanhos_diferentes_usa_o_pl_de_cada_um():
    # FIC aplica R$10 em A (PL 100, tem R$90 de XXXX3) e R$10 em B (PL 1000, tem R$900 de YYYY3)
    diretas = _diretas([("A", "XXXX3", 90.0), ("B", "YYYY3", 900.0)])
    arestas = _arestas([("FIC", "A", 10.0), ("FIC", "B", 10.0)])
    out = resolver_fic(diretas, arestas, _pl([("A", 100.0), ("B", 1000.0)]), {"FIC"})
    pesos, valores = _pesos(out, "FIC")
    assert valores["XXXX3"] == pytest.approx(9.0) and valores["YYYY3"] == pytest.approx(9.0)
    assert pesos["XXXX3"] == pytest.approx(0.5)     # o original dava ~0,09 / 0,91 (escala do fundo investido)
    assert set(out["origem"]) == {"BLC_4_via_1FIC"}


def test_fundo_misto_soma_posicao_direta_e_indireta():
    diretas = _diretas([("F", "ZZZZ3", 50.0), ("A", "XXXX3", 90.0), ("A", "ZZZZ3", 10.0)])
    arestas = _arestas([("F", "A", 50.0)])
    out = resolver_fic(diretas, arestas, _pl([("A", 100.0)]), {"F", "A"})
    _, v = _pesos(out, "F")
    assert v["ZZZZ3"] == pytest.approx(55.0) and v["XXXX3"] == pytest.approx(45.0)   # o original ignorava a parte via FIC
    z = out[(out["CNPJ_norm"] == "F") & (out["CD_ATIVO"] == "ZZZZ3")].iloc[0]
    assert z["detentores"] == "A+F" and z["origem"] == "BLC_4+BLC_4_via_1FIC"
    _, va = _pesos(out, "A")
    assert va["XXXX3"] == pytest.approx(90.0)


def test_sem_pl_do_fundo_investido_usa_o_total_aplicado_e_ciclos_nao_travam():
    diretas = _diretas([("A", "XXXX3", 80.0)])
    arestas = _arestas([("FIC", "A", 40.0), ("A", "FIC", 20.0)])      # ciclo FIC <-> A
    out = resolver_fic(diretas, arestas, _pl([]).reindex(columns=["CNPJ_norm", "DT_COMPTC", "VL_PATRIM_LIQ"]),
                       {"FIC"})
    _, v = _pesos(out, "FIC")
    assert v["XXXX3"] == pytest.approx(40.0 / 100.0 * 80.0)           # denominador = 80 (ações) + 20 (cotas)


def test_profundidade_maxima():
    diretas = _diretas([("D", "XXXX3", 100.0)])
    arestas = _arestas([("A", "B", 10.0), ("B", "C", 10.0), ("C", "D", 10.0)])
    pl = _pl([("B", 10.0), ("C", 10.0), ("D", 100.0)])
    assert resolver_fic(diretas, arestas, pl, {"A"}, profundidade=2).empty
    assert not resolver_fic(diretas, arestas, pl, {"A"}, profundidade=3).empty


def test_carregar_blc4_filtra_tipos_de_aplicacao(tmp_path):
    linhas = [("Ações", "AAAA3"), ("Ações e outros TVM cedidos em empréstimo", "AAAA3"),
              ("Certificado ou recibo de depósito de valores mobiliários", "UNIT11"),
              ("Brazilian Depository Receipt - BDR", "AAPL34"), ("Debêntures", "DEBX11"),
              ("Obrigações por ações e outros TVM recebidos em empréstimo", "BBBB4"),
              ("Opções - Posições titulares", "AAAAF100")]
    df = pd.DataFrame([{"CNPJ_FUNDO_CLASSE": "11.111.111/0001-11", "DT_COMPTC": "2025-03-31", "TP_APLIC": t,
                        "CD_ATIVO": c, "DS_ATIVO": c, "QT_POS_FINAL": 1, "VL_MERC_POS_FINAL": 10.0} for t, c in linhas])
    arq = tmp_path / "cda_fi_BLC_4_202503.csv"
    df.to_csv(arq, sep=";", index=False, encoding="latin1")
    out = filtrar_ativos(carregar_blc4([arq], CarteirasCfg()))
    assert sorted(out["CD_ATIVO"]) == ["AAAA3", "AAAA3", "AAPL34", "UNIT11"]


def test_escolher_subclasse_usa_sempre_a_mesma_serie():
    datas = pd.bdate_range("2025-01-01", periods=30)
    a = pd.DataFrame({"CNPJ_norm": "X", "ID_SUBCLASSE": "1", "DT_COMPTC": datas, "VL_QUOTA": 1.0, "VL_PATRIM_LIQ": 700.0})
    b = pd.DataFrame({"CNPJ_norm": "X", "ID_SUBCLASSE": "2", "DT_COMPTC": datas, "VL_QUOTA": 90.0, "VL_PATRIM_LIQ": 300.0})
    mistura = pd.concat([a, b]).sample(frac=1.0, random_state=3)
    out = escolher_subclasse(mistura)
    assert len(out) == 30 and set(out["ID_SUBCLASSE"]) == {"1"}       # o original alternava entre as duas
    assert out["VL_QUOTA"].pct_change().abs().max() == 0.0
