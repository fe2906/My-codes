import numpy as np
import pandas as pd
import pytest

from cvm_holdings.config import ConfiancaCfg, EstimadorCfg
from cvm_holdings.estimador import (calcular_r2, estimar_na_data, fator_confianca, resolver_pesos,
                                    zerar_deltas_pequenos)


def _retornos(n_obs=60, n=4, seed=0):
    rng = np.random.default_rng(seed)
    return rng.normal(0, 0.015, (n_obs, n))


def test_resolver_pesos_recupera_os_pesos_verdadeiros_sem_penalidade():
    X = _retornos()
    w_real = np.array([0.4, 0.3, 0.2, 0.1])
    w0 = np.full(4, 0.25)
    w, ok = resolver_pesos(X @ w_real, X, w0, lam=0.0)
    assert ok
    assert np.allclose(w, w_real, atol=1e-4)
    assert w.min() >= 0 and abs(w.sum() - 1) < 1e-9


def test_resolver_pesos_penalidade_alta_fica_na_carteira_divulgada():
    X = _retornos()
    w0 = np.array([0.1, 0.2, 0.3, 0.4])
    w, ok = resolver_pesos(X @ np.array([0.4, 0.3, 0.2, 0.1]), X, w0, lam=1e3)
    assert ok and np.allclose(w, w0, atol=1e-3)


def test_resolver_pesos_respeita_nao_negatividade():
    X = _retornos()
    y = X @ np.array([1.5, -0.5, 0.0, 0.0])        # "verdade" fora do simplex
    w, ok = resolver_pesos(y, X, np.full(4, 0.25), lam=0.0)
    assert ok and w.min() >= -1e-12 and abs(w.sum() - 1) < 1e-9


def test_fator_confianca():
    c = ConfiancaCfg()
    assert fator_confianca(0.40, c) == 0.0          # sem sinal
    assert fator_confianca(0.75, c) == pytest.approx(c.alpha_max)
    assert fator_confianca(0.92, c) == 0.0          # fora da parábola
    assert fator_confianca(0.99, c) == 0.0          # sobreajuste
    assert fator_confianca(None, c) == 0.0 and fator_confianca(float("nan"), c) == 0.0
    assert 0 < fator_confianca(0.70, c) < c.alpha_max


def test_zerar_deltas_pequenos_mantem_exatamente_o_peso_divulgado():
    w0 = np.array([0.30, 0.30, 0.20, 0.20])
    w = np.array([0.305, 0.25, 0.245, 0.20])         # só os ativos 2 e 3 mudaram mais que 1 pp
    out = zerar_deltas_pequenos(w, w0, 0.01)
    assert out[0] == w0[0] and out[3] == w0[3]      # o original renormalizava e "descongelava" esses pesos
    assert abs(out.sum() - 1) < 1e-12
    assert np.array_equal(zerar_deltas_pequenos(w0 + 0.001, w0, 0.01), w0)


def test_r2_de_serie_constante_e_zero():
    assert calcular_r2(np.zeros(10), np.zeros(10)) == 0.0
    y = np.arange(10.0)
    assert calcular_r2(y, y) == 1.0


# ---------- estimar_na_data com um fundo construído à mão ----------
def _mundo(seed=1):
    rng = np.random.default_rng(seed)
    datas = pd.bdate_range("2024-01-01", "2024-04-30")
    tickers = ["AAAA3", "BBBB4", "CCCC3"]
    ret = pd.DataFrame(rng.normal(0.0005, 0.015, (len(datas), 3)), index=datas, columns=tickers)
    precos = 20 * (1 + ret).cumprod()
    d_base = pd.Timestamp("2024-01-31")
    w_div = np.array([0.5, 0.3, 0.2])                  # carteira divulgada em d_base
    w_novo = np.array([0.3, 0.3, 0.4])                 # o gestor mudou logo depois
    r_cota = ret.loc[ret.index > d_base] @ w_novo
    cota = pd.concat([pd.Series([1.0], index=[d_base]), (1 + r_cota).cumprod()])
    carteira = pd.DataFrame({"CNPJ_norm": "1" * 14, "DT_COMPTC": d_base, "CD_ATIVO": tickers,
                             "DS_ATIVO": tickers, "QT_POS_FINAL": 1.0, "VL_MERC_POS_FINAL": w_div * 1e6,
                             "origem": "BLC_4", "detentores": "1" * 14})
    return carteira, cota, precos, w_novo


def _cfg_livre():
    """Sem as travas conservadoras: o modelo responde por 100% da estimativa."""
    return EstimadorCfg(lambda_ridge=1e-6, escala_lambda="relativa", limiar_delta=0.0,
                        confianca=ConfiancaCfg(r2_min=0.0, r2_max=1.0, r2_centro=1.0, r2_largura=10.0,
                                               alpha_max=1.0, alpha_min=0.0))


def test_estimar_recupera_a_troca_do_gestor():
    carteira, cota, precos, w_novo = _mundo()
    r = estimar_na_data(carteira, cota, precos, pd.Timestamp("2024-04-30"), _cfg_livre())
    assert r.modelo_usado and r.r2 > 0.99
    est = r.carteira_estimada.set_index("CD_ATIVO")["w_estimado"]
    assert np.allclose(est[["AAAA3", "BBBB4", "CCCC3"]].to_numpy(), w_novo, atol=0.01)
    assert abs(est.sum() - 1) < 1e-9


def test_calibracao_original_e_conservadora():
    """lambda absoluto = 1 domina a soma de quadrados de retornos diários: a estimativa fica na divulgada."""
    carteira, cota, precos, _ = _mundo()
    r = estimar_na_data(carteira, cota, precos, pd.Timestamp("2024-04-30"), EstimadorCfg())
    assert r.modelo_usado
    assert np.allclose(r.carteira_estimada["delta_pp"], 0.0)


def test_estimar_sem_dados_suficientes_repete_a_divulgada_com_motivo():
    carteira, cota, precos, _ = _mundo()
    r = estimar_na_data(carteira, cota.iloc[:5], precos, pd.Timestamp("2024-04-30"), EstimadorCfg())
    assert not r.modelo_usado and "cota" in r.motivo
    assert np.allclose(r.carteira_estimada["w_estimado"], r.carteira_estimada["w_anterior"])
    r2 = estimar_na_data(carteira, cota, precos.drop(columns=["AAAA3", "BBBB4", "CCCC3"]),
                         pd.Timestamp("2024-04-30"), EstimadorCfg())
    assert not r2.modelo_usado and "preço" in r2.motivo


def test_data_de_corte_nunca_usa_a_carteira_da_propria_data():
    carteira, cota, precos, _ = _mundo()
    assert estimar_na_data(carteira, cota, precos, pd.Timestamp("2024-01-31"), EstimadorCfg(),
                           data_corte=pd.Timestamp("2024-01-31")) is None


def test_ativo_sem_preco_mantem_o_peso_divulgado():
    carteira, cota, precos, _ = _mundo()
    extra = carteira.iloc[[0]].assign(CD_ATIVO="SEMP3", VL_MERC_POS_FINAL=0.25e6)
    r = estimar_na_data(pd.concat([carteira, extra]), cota, precos, pd.Timestamp("2024-04-30"), _cfg_livre())
    linha = r.carteira_estimada.set_index("CD_ATIVO").loc["SEMP3"]
    assert linha["w_estimado"] == pytest.approx(linha["w_anterior"])
    assert abs(r.carteira_estimada["w_estimado"].sum() - 1) < 1e-9
