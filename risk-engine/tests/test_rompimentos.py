from __future__ import annotations

from datetime import date

import pytest

from risk_engine import rompimentos as rmp
from risk_engine.config import AprovacaoCfg

REGRAS = AprovacaoCfg(justificadores=["g1", "g2"], comite=["c1", "c2", "c3", "g2"], aprovacoes_necessarias=2)
D0, D1, D2 = date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 20)


def _rompimento(metrica="var_ewma_bps", valor=250.0):
    return {"fundo": "F", "metrica": metrica, "valor": valor, "limite_max": 200.0, "modo": "normal",
            "data_ref": D0.isoformat()}


def _estado_com_rompimento():
    e = rmp.estado_vazio()
    rmp.atualizar(e, [_rompimento()], D0)
    return e


def test_ciclo_completo_ate_resolver():
    e = _estado_com_rompimento()
    k = "F__var_ewma_bps"
    assert e["ativos"][k]["status"] == "pendente"
    rmp.justificar(e, k, "g1", "posição tática", "2026-01-15", REGRAS, D0)
    rmp.aprovar(e, k, "c1", REGRAS, D1)
    assert e["ativos"][k]["status"] == "justificado"
    rmp.aprovar(e, k, "c2", REGRAS, D1)
    assert e["ativos"][k]["status"] == "aprovado"
    res = rmp.atualizar(e, [], D1)
    assert res["resolvidos"] == [k] and not e["ativos"] and e["historico"][0]["status"] == "resolvido"
    assert [ev["evento"] for ev in e["historico"][0]["eventos"]] == [
        "detectado", "justificado", "aprovado_por", "aprovado_por", "aprovado", "resolvido"]


def test_aprovar_antes_de_justificar_e_recusado():
    """A aprovação só é aceita depois da justificativa."""
    e = _estado_com_rompimento()
    with pytest.raises(rmp.ErroTransicao, match="justificado"):
        rmp.aprovar(e, "F__var_ewma_bps", "c1", REGRAS, D0)


def test_segregacao_de_funcoes():
    e = _estado_com_rompimento()
    k = "F__var_ewma_bps"
    rmp.justificar(e, k, "g2", "texto", "2026-01-15", REGRAS, D0)
    with pytest.raises(rmp.ErroTransicao, match="justificou"):
        rmp.aprovar(e, k, "g2", REGRAS, D0)        # g2 está no comitê, mas justificou
    with pytest.raises(rmp.ErroTransicao, match="comitê"):
        rmp.aprovar(e, k, "g1", REGRAS, D0)
    rmp.aprovar(e, k, "c1", REGRAS, D0)
    with pytest.raises(rmp.ErroTransicao, match="já aprovou"):
        rmp.aprovar(e, k, "c1", REGRAS, D0)
    with pytest.raises(rmp.ErroTransicao, match="não pode justificar"):
        rmp.justificar(e, k, "c3", "texto", "2026-01-15", REGRAS, D0)


def test_nova_justificativa_zera_aprovacoes():
    e = _estado_com_rompimento()
    k = "F__var_ewma_bps"
    rmp.justificar(e, k, "g1", "v1", "2026-01-15", REGRAS, D0)
    rmp.aprovar(e, k, "c1", REGRAS, D0)
    rmp.justificar(e, k, "g1", "v2", "2026-01-30", REGRAS, D1)
    assert e["ativos"][k]["aprovacoes"] == [] and e["ativos"][k]["justificativa"] == "v2"


def test_prazo_vencido_volta_a_exigir_justificativa():
    e = _estado_com_rompimento()
    k = "F__var_ewma_bps"
    rmp.justificar(e, k, "g1", "texto", "2026-01-10", REGRAS, D0)
    rmp.aprovar(e, k, "c1", REGRAS, D0)
    rmp.aprovar(e, k, "c2", REGRAS, D0)
    res = rmp.atualizar(e, [_rompimento(valor=260)], D2)
    assert res["vencidos"] == [k] and e["ativos"][k]["status"] == "vencido" and e["ativos"][k]["aprovacoes"] == []
    assert e["ativos"][k]["valor"] == 260


def test_validacoes_da_justificativa():
    e = _estado_com_rompimento()
    k = "F__var_ewma_bps"
    with pytest.raises(rmp.ErroTransicao, match="anterior"):
        rmp.justificar(e, k, "g1", "texto", "2025-12-31", REGRAS, D0)
    with pytest.raises(rmp.ErroTransicao, match="inválida"):
        rmp.justificar(e, k, "g1", "texto", "31/01/2026", REGRAS, D0)
    with pytest.raises(rmp.ErroTransicao, match="vazia"):
        rmp.justificar(e, k, "g1", "  ", "2026-01-31", REGRAS, D0)
    with pytest.raises(rmp.ErroTransicao, match="não está ativo"):
        rmp.aprovar(e, "X__y", "c1", REGRAS, D0)


def test_notificacao_uma_vez_por_dia_e_persistencia(tmp_path):
    e = _estado_com_rompimento()
    p = rmp.pendencias(e, D0)
    assert len(p) == 1 and "aguardando justificativa" in rmp.texto_pendencias(p, REGRAS, D0)
    rmp.registrar_notificacao(e, [x["id"] for x in p], D0)
    assert rmp.pendencias(e, D0) == [] and len(rmp.pendencias(e, D1)) == 1
    arq = tmp_path / "estado.json"
    rmp.salvar(e, arq)
    assert rmp.carregar(arq) == e
