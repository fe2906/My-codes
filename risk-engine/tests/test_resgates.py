from __future__ import annotations

import numpy as np
import pandas as pd

from risk_engine import resgates


def _mov(linhas):
    df = pd.DataFrame(linhas, columns=["data", "cotista", "tipo", "cotas"])
    df["data"] = pd.to_datetime(df["data"])
    df["valor"] = df["cotas"] * 10.0
    df["fundo"] = "F"
    return df


def test_fifo_com_aportes_multiplos_e_resgates_parciais():
    """FIFO por cotas: aportes antigos são consumidos antes dos novos, e todos os
    resgates parciais entram."""
    mov = _mov([("2026-01-01", "c1", "APLICACAO", 100), ("2026-01-11", "c1", "APLICACAO", 50),
                ("2026-01-21", "c1", "RESGATE", 120), ("2026-02-20", "c1", "RESGATE", 30)])
    pares, sem_lastro = resgates.pares_fifo(mov)
    assert sem_lastro == 0
    assert pares[["dias", "cotas"]].values.tolist() == [[20, 100], [10, 20], [40, 30]]


def test_resgate_no_mesmo_dia_entra_na_primeira_faixa():
    mov = _mov([("2026-01-01", "c1", "APLICACAO", 10), ("2026-01-01", "c1", "RESGATE", 10),
                ("2026-01-01", "c2", "APLICACAO", 10), ("2026-03-01", "c2", "RESGATE", 10)])
    pares, _ = resgates.pares_fifo(mov)
    dist = resgates.distribuicao_permanencia(pares, [0, 5, 30])
    assert dist["n"].tolist() == [1, 0, 1]            # com (0, 5] o resgate de 0 dias sumia da conta
    assert np.isclose(dist["prob_numero"].sum(), 1) and np.isclose(dist["prob_valor"].sum(), 1)
    assert dist["faixa"].astype(str).tolist() == ["0-5d", "6-30d", ">30d"]


def test_resgate_sem_lastro_e_contado():
    pares, sem_lastro = resgates.pares_fifo(_mov([("2026-01-01", "c1", "RESGATE", 5)]))
    assert pares.empty and sem_lastro == 5


def test_matriz_por_vertice():
    datas = pd.bdate_range("2026-01-01", periods=10)
    nav = pd.DataFrame({"data": datas, "pl": 1000.0})
    mov = pd.DataFrame({"data": [datas[3], datas[4]], "tipo": "RESGATE", "valor": [10.0, 30.0]})
    m = resgates.matriz_vertices(mov, nav, [1, 2], 0.95).set_index("vertice_du")
    assert np.isclose(m.loc[1, "maximo"], 0.03) and np.isclose(m.loc[2, "maximo"], 0.04)
    assert m.loc[1, "n_janelas"] == 9


def test_cobertura():
    matriz = pd.DataFrame({"vertice_du": [1, 5], "q95": [0.02, 0.5]})
    curva = pd.Series([0.3, 0.4, 0.45, 0.48, 0.49], index=[1, 2, 3, 4, 5])
    c = resgates.cobertura(matriz, curva, 0.95)
    assert np.allclose(c["indice_liquidez"], [15, 0.98]) and c["cobre"].tolist() == [True, False]


def test_fluxos_sinteticos(cfg, sinteticos):
    from risk_engine import liquidez
    from risk_engine.dados import pl_atual
    curva = liquidez.calcular(sinteticos["carteira"], pl_atual(sinteticos["nav"]), cfg.liquidez)["liquidez_curva"]
    r = resgates.calcular(sinteticos["movimentacoes"], sinteticos["nav"], curva, cfg.resgates)
    assert (r["resgates_pares"]["dias"] >= 0).all()
    assert r["resgates_vertices"]["media"].is_monotonic_increasing
    assert len(r["resgates_cobertura"]) == len(cfg.resgates.vertices_du)
