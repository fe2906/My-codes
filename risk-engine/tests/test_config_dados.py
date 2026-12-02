from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import yaml

from risk_engine import dados, dados_sinteticos
from risk_engine.config import carregar_config
from risk_engine.rotulos import nome_cenario, rotulo_confianca, rotulo_participacao

from conftest import CONFIG


def test_rotulos_saem_dos_parametros():
    assert nome_cenario(1764, 0.99) == "es_7a_99"          # rótulo derivado dos parâmetros
    assert nome_cenario(3024, 0.99966) == "es_12a_99.966"
    assert nome_cenario(90, 0.95) == "es_90d_95"
    assert rotulo_confianca(0.999) == "99.9" and rotulo_participacao(1.0) == "100"


def test_config_valida_e_cenarios(cfg):
    nomes = [n for n, _, _ in cfg.mercado.cenarios]
    assert len(nomes) == len(set(nomes)) == len(cfg.mercado.es_janelas)
    assert len(cfg.liquidez.grade_aum) == len(set(cfg.liquidez.grade_aum))


def test_chave_desconhecida_e_erro(tmp_path):
    bruto = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    bruto["mercado"]["janela_volx"] = 90
    (tmp_path / "config").mkdir()
    arq = tmp_path / "config" / "c.yaml"
    arq.write_text(yaml.safe_dump(bruto), encoding="utf-8")
    with pytest.raises(ValueError, match="janela_volx"):
        carregar_config(arq)


def test_stop_com_chave_invalida_e_erro(tmp_path):
    bruto = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    bruto["limites"]["perfis"]["direcional"]["stop"]["gros_max"] = 1.0
    (tmp_path / "config").mkdir()
    arq = tmp_path / "config" / "c.yaml"
    arq.write_text(yaml.safe_dump(bruto), encoding="utf-8")
    with pytest.raises(ValueError, match="gros_max"):
        carregar_config(arq)


def test_gerador_deterministico(cfg, sinteticos):
    outra = dados_sinteticos.gerar_tudo(cfg)
    for k, df in sinteticos.items():
        pd.testing.assert_frame_equal(df, outra[k])


def test_gerador_propriedades(cfg, sinteticos):
    ret, cart, nav = sinteticos["retornos"], sinteticos["carteira"], sinteticos["nav"]
    assert ret.shape[0] == cfg.sinteticos.n_dias
    ipo = f"ACAO{cfg.sinteticos.n_acoes:02d}"
    assert ret[ipo].isna().sum() == cfg.sinteticos.n_dias - cfg.sinteticos.dias_ipo
    # caudas pesadas: curtose do benchmark acima da normal
    assert ret["IDX_AMPLO"].kurt() > 1
    # exposição = notional / PL do fundo
    pl = nav.groupby("carteira")["pl"].last()
    fundos = cart[cart["carteira"].isin(pl.index)]
    np.testing.assert_allclose(fundos["exposicao"], fundos["notional"] / fundos["carteira"].map(pl))
    assert (sinteticos["movimentacoes"]["cotas"] > 0).all()


def test_dados_de_exemplo_batem_com_o_gerador(cfg, sinteticos):
    """exemplos/ é exatamente o que o gerador produz com a seed da config."""
    ret = dados.ler_retornos(cfg)
    np.testing.assert_allclose(ret.to_numpy(), sinteticos["retornos"].to_numpy(), rtol=1e-9, equal_nan=True)


def test_proxy_beta(sinteticos, cfg):
    ret = sinteticos["retornos"]
    ipo = f"ACAO{cfg.sinteticos.n_acoes:02d}"
    p = dados.preparar_retornos(ret, "proxy_beta", "IDX_AMPLO")
    z = dados.preparar_retornos(ret, "zero")
    ok = ret[ipo].notna()
    beta = np.cov(ret.loc[ok, ipo], ret.loc[ok, "IDX_AMPLO"])[0, 1] / ret.loc[ok, "IDX_AMPLO"].var()
    np.testing.assert_allclose(p.loc[~ok, ipo], beta * ret.loc[~ok, "IDX_AMPLO"])
    assert (z.loc[~ok, ipo] == 0).all() and not p.isna().any().any()
    # com retorno zero a carteira "não oscila" antes do IPO: a vol de longo prazo fica menor
    assert p[ipo].std() > z[ipo].std()


def test_serie_sem_historico_e_erro(sinteticos):
    cart = sinteticos["carteira"].copy()
    cart.loc[0, "ativo"] = "NAO_EXISTE"
    with pytest.raises(ValueError, match="NAO_EXISTE"):
        dados.conferir_series(sinteticos["retornos"], cart, ["FUNDO_A"])
