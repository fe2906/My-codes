from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm

from risk_engine import limites
from risk_engine.config import PerfilLimites


def test_netting_do_hedge_de_indice():
    pos = pd.DataFrame({"ativo": ["A", "B", "ETF", "FUT", "USD"],
                        "classe": ["acao", "acao", "etf_indice", "futuro_indice", "fx"],
                        "notional": [100.0, -40.0, 30.0, -80.0, 50.0]})
    net, gross = limites.exposicao_posicoes(pos, ["acao", "etf_indice", "futuro_indice"], {"hedge": ["ETF", "FUT"]})
    assert net == 100 - 40 + 30 - 80              # câmbio fora das classes de exposição
    assert gross == 100 + 40 + abs(30 - 80)        # ETF comprado e futuro vendido se compensam antes do módulo


def test_exposicao_historica_bate_com_a_carteira(cfg, sinteticos):
    """Último dia dos agregados = exposição calculada posição a posição."""
    expo, cart = sinteticos["exposicoes"], sinteticos["carteira"]
    eh = limites.exposicao_historica(expo, cfg.limites.grupos_netting)
    for fundo in cfg.limites.fundos:
        net, gross = limites.exposicao_posicoes(cart[cart["carteira"] == fundo], cfg.limites.classes_exposicao,
                                                cfg.limites.grupos_netting)
        ult = eh[eh["carteira"] == fundo].iloc[-1]
        assert np.isclose(ult["net_rs"], net) and np.isclose(ult["gross_rs"], gross)


def test_var_ewma_sem_contagem_dupla():
    r = pd.Series(np.random.default_rng(2).normal(0, 0.01, 200))
    v = limites.var_ewma_bps(r, 0.94, 60, 0.95)
    assert v.iloc[:60].isna().all()
    s2 = np.var(r.iloc[:60], ddof=1)
    for x in r.iloc[60:]:                 # recursão começa no 61º retorno
        s2 = 0.94 * s2 + 0.06 * x**2
    assert np.isclose(v.iloc[-1], norm.ppf(0.95) * np.sqrt(s2) * 1e4)


def test_drawdown_janela_e_high_water_mark():
    cota = pd.Series([100, 120, 90, 95, 100, 101.0])
    assert np.isclose(limites.perda_desde_pico(cota, None).iloc[2], 0.25)
    assert np.isclose(limites.perda_desde_pico(cota, 2).iloc[-1], 0.0)        # janela curta esquece o pico
    assert np.isclose(limites.perda_desde_pico(cota, None).iloc[-1], 1 - 101 / 120)


def test_modo_stop_nao_colapsa_a_faixa():
    """Em modo stop, net/gross têm faixas próprias (não um ponto único em que qualquer valor rompe)."""
    p = PerfilLimites(net_min=0.5, net_max=1.1, stop={"net_min": 0.3, "net_max": 0.7})
    lim = limites.limites_vigentes(p, em_stop=True)
    assert (lim["net_min"], lim["net_max"]) == (0.3, 0.7)
    assert limites.classificar(0.5, lim["net_min"], lim["net_max"]) == "OK"
    assert limites.classificar(0.8, lim["net_min"], lim["net_max"]) == "ROMPIDO"
    assert limites.limites_vigentes(PerfilLimites(gross_max=2.0, stop={"var_bps_max": 50}), True)["gross_max"] == 2.0


def test_classificar():
    assert limites.classificar(np.nan, 0, 1) == "n/d"
    assert limites.classificar(5, None, None) == "sem limite"
    assert limites.classificar(-0.1, -0.2, None) == "OK"


def test_avaliacao_dos_fundos(cfg, sinteticos):
    status, hist = limites.avaliar(cfg, sinteticos["nav"], sinteticos["exposicoes"], sinteticos["carteira"])
    assert set(status["fundo"]) == set(cfg.limites.fundos)
    assert len(status) == len(cfg.limites.fundos) * len(limites.METRICAS)
    assert status["status"].isin(["OK", "ROMPIDO", "n/d", "sem limite"]).all()
    assert len(hist) == len(cfg.limites.fundos) * cfg.limites.dias_historico
    # o modo stop é decidido pelo gatilho de drawdown do perfil
    for fundo, g in status.groupby("fundo"):
        dd = g.set_index("metrica").loc["drawdown", "valor"]
        gatilho = cfg.limites.perfis[cfg.limites.fundos[fundo]].drawdown_gatilho_stop
        assert (g["modo"].iloc[0] == "stop") == (dd >= gatilho)
