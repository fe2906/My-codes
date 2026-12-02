from datetime import date

import numpy as np
import pandas as pd

from cvm_holdings.backtest import comparar
from cvm_holdings.config import BacktestCfg, YahooCfg
from cvm_holdings.precos import FontePrecos, ler_arquivo_precos, obter_precos, precos_largos, simbolo_yahoo
from cvm_holdings.precos.base import vazio


def _cart(pesos):
    return pd.DataFrame({"CD_ATIVO": list(pesos), "VL_MERC_POS_FINAL": [v * 100 for v in pesos.values()]})


BASE = {"A": 0.5, "B": 0.3, "C": 0.2}
REAL = {"A": 0.4, "B": 0.3, "C": 0.3}


def _est(pesos):
    return pd.DataFrame({"CD_ATIVO": list(BASE), "w_estimado": [pesos.get(t, 0.0) for t in BASE]})


def test_sem_previsao_metricas_de_sinal_ficam_indefinidas():
    m = comparar(_est(BASE), _cart(REAL), _cart(BASE), BacktestCfg())
    assert m["ganho_vs_naive"] == 0.0 and m["cobertura"] == 0.0
    assert np.isnan(m["dir_acc"]) and np.isnan(m["topk_prec"])     # o original contava como erro / acerto ao acaso


def test_previsao_perfeita():
    m = comparar(_est(REAL), _cart(REAL), _cart(BASE), BacktestCfg())
    assert m["mae_w"] == 0.0 and m["ganho_vs_naive"] > 0
    assert m["dir_acc"] == 1.0 and m["cobertura"] == 1.0 and m["topk_prec"] == 1.0


def test_previsao_na_direcao_errada():
    m = comparar(_est({"A": 0.6, "B": 0.3, "C": 0.1}), _cart(REAL), _cart(BASE), BacktestCfg())
    assert m["dir_acc"] == 0.0 and m["ganho_vs_naive"] < 0


# ---------------------------------------------------------------- preços
def test_ler_arquivo_precos_largo_e_longo(tmp_path):
    largo = tmp_path / "largo.csv"
    largo.write_text("data,PETR4,AAPL US\n2025-01-02,30.5,190\n2025-01-03,31,\n", encoding="utf-8")
    longo = tmp_path / "longo.csv"
    longo.write_text("ticker;data;preco\nPETR4;2025-01-02;30.5\nPETR4;2025-01-03;31\n", encoding="utf-8")
    a, b = ler_arquivo_precos(largo), ler_arquivo_precos(longo)
    assert len(a) == 3 and set(a["ticker"]) == {"PETR4", "AAPL US"}
    assert len(b) == 2 and b["preco"].tolist() == [30.5, 31.0]
    w = precos_largos(a)
    assert list(w.columns) == ["AAPL US", "PETR4"] and np.isnan(w.loc["2025-01-03", "AAPL US"])


def test_simbolo_yahoo():
    c = YahooCfg()
    assert simbolo_yahoo("PETR4", c) == "PETR4.SA" and simbolo_yahoo("TAEE11", c) == "TAEE11.SA"
    assert simbolo_yahoo("AAPL US", c) == "AAPL" and simbolo_yahoo("RIO LN", c) == "RIO.L"
    assert simbolo_yahoo("BRK/B US", c) == "BRK-B"
    assert simbolo_yahoo("XYZ ZZ", c) is None


class FonteFalsa(FontePrecos):
    nome = "falsa"

    def __init__(self):
        self.pedidos = []

    def baixar(self, tickers, inicio, fim):
        self.pedidos.append(sorted(tickers))
        datas = pd.bdate_range(inicio, fim)
        if not tickers:
            return vazio()
        return pd.DataFrame([(t, d, 10.0) for t in tickers for d in datas], columns=["ticker", "data", "preco"])


def test_cache_de_precos_so_baixa_o_que_falta(tmp_path):
    f = FonteFalsa()
    ini, fim = date(2025, 1, 1), date(2025, 1, 31)
    obter_precos(f, ["A", "B"], ini, fim, tmp_path, hoje=date(2025, 2, 1))
    px = obter_precos(f, ["A", "B", "C"], ini, fim, tmp_path, hoje=date(2025, 2, 1))
    assert f.pedidos == [["A", "B"], ["C"]]          # o original só rebaixava tudo quando o cache "envelhecia"
    assert set(px["ticker"]) == {"A", "B", "C"}
    obter_precos(f, ["A"], ini, date(2025, 2, 28), tmp_path, hoje=date(2025, 3, 1))   # janela maior + cache vencido
    assert f.pedidos[-1] == ["A"]
