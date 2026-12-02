from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from risk_engine import liquidez
from risk_engine.config import LiquidezCfg

LQ = LiquidezCfg(classes_acoes=["acao"], classes_liquidez_imediata=["futuro_indice"], participacoes_adv=[0.25, 1.0],
                 participacao_curva=0.25, horizontes_resumo=[1, 5])
POS = pd.DataFrame({"carteira": "F", "ativo": ["X", "Y", "FUT"], "classe": ["acao", "acao", "futuro_indice"],
                    "quantidade": [1000.0, -400.0, -10.0], "notional": [10000.0, -8000.0, -5000.0],
                    "adv_30d": [400.0, 1000.0, 1e5], "free_float": [1e5, 1e5, np.nan],
                    "short_interest": [1e4, 2e3, np.nan]})


def test_cem_por_cento_do_adv_leva_um_quarto_do_prazo():
    d25 = liquidez.dias_para_zerar(POS["quantidade"][:2], POS["adv_30d"][:2], 0.25)
    d100 = liquidez.dias_para_zerar(POS["quantidade"][:2], POS["adv_30d"][:2], 1.0)
    np.testing.assert_allclose(d25, [10, 1.6])
    np.testing.assert_allclose(d100, d25 / 4)     # 4x o volume negociável -> 1/4 do prazo
    assert np.isinf(liquidez.dias_para_zerar([1], [np.nan], 0.25)[0])


def test_curva_monotona_chega_a_um_e_derivativo_no_dia_1():
    pos = liquidez.posicoes_carteira(POS, "F")
    cv = liquidez.curva_liquidacao(pos, 0.25, 20, LQ)
    assert np.all(np.diff(cv["pct"]) >= 0) and np.isclose(cv["pct"][-1], 1)
    assert (cv["frac"].loc["FUT"] == 1).all()
    assert np.isclose(cv["pct"][0], (0.1 * 10000 + 0.625 * 8000 + 5000) / 23000)


def test_short_interest_so_para_vendidos():
    t = liquidez.tabela_liquidez(liquidez.posicoes_carteira(POS, "F"), LQ).set_index("ativo")
    assert np.isnan(t.loc["X", "pct_short_interest"]) and np.isclose(t.loc["Y", "pct_short_interest"], 0.2)


def test_simulacao_aum_unica_e_linear():
    pos = liquidez.posicoes_carteira(POS, "F")
    s = liquidez.simular_aum(pos, 1e8, [1e8, 2e8, 3e8], LQ)
    np.testing.assert_allclose(s["dias_max_25"], [10, 20, 30])
    assert s["pct_liq_5d"].is_monotonic_decreasing
    with pytest.raises(ValueError, match="repetidos"):
        liquidez.simular_aum(pos, 1e8, [1e8, 1e8], LQ)


def test_consolidado_soma_em_modulo():
    cart = pd.concat([POS, POS.assign(carteira="G", quantidade=-POS["quantidade"], notional=-POS["notional"])])
    c = liquidez.posicoes_carteira(cart, "CONSOLIDADO", ["F", "G"]).set_index("ativo")
    assert c.loc["X", "quantidade"] == 2000 and c.loc["X", "quantidade_vendida"] == 1000


def test_aum_maior_piora_a_liquidez(cfg, sinteticos):
    from risk_engine.dados import pl_atual
    r = liquidez.calcular(sinteticos["carteira"], pl_atual(sinteticos["nav"]), cfg.liquidez)
    aum = r["liquidez_aum"]
    assert aum["aum"].is_unique and aum["dias_max_25"].is_monotonic_increasing
    assert aum["pct_liq_5d"].is_monotonic_decreasing
    # PL base = soma dos PLs dos fundos do consolidado (e não o PL de um fundo só)
    pl = pl_atual(sinteticos["nav"])
    assert np.isclose(aum["pl_base"].iloc[0], sum(pl[f] for f in cfg.liquidez.consolidado))
