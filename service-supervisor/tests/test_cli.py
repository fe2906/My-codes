"""Linha de comando contra o PM2 simulado: adicionar sem religar os outros."""
import json

import pytest

from conftest import proc
from supervisor_servicos import cli


@pytest.fixture
def ambiente(tmp_path, monkeypatch, inventario_arq, relogio):
    demo = tmp_path / "demo"
    demo.mkdir()
    jlist = demo / "pm2_jlist.json"
    jlist.write_text(json.dumps([proc("a", inicio=relogio.t - 3600, reinicios=5)]), encoding="utf-8")
    arq = inventario_arq([{"nome": "a", "script": "a.py", "batimento": {"tipo": "cliente"}},
                          {"nome": "b", "script": "b.py", "batimento": {"tipo": "cliente"}},
                          {"nome": "c", "script": "c.py", "ativo": False}])
    monkeypatch.setenv("SUPERVISOR_DEMO", str(demo))
    monkeypatch.setenv("SUPERVISOR_INVENTARIO", str(arq))
    return lambda: {p["name"]: p["pm2_env"] for p in json.loads(jlist.read_text(encoding="utf-8"))}


def test_iniciar_sem_nome_sobe_so_o_que_falta(ambiente):
    assert cli.main(["iniciar"]) == 0
    estado = ambiente()
    assert set(estado) == {"a", "b", "supervisor-vigia"}
    assert estado["a"]["restart_time"] == 5                       # o que já rodava não foi religado


def test_iniciar_quem_ja_roda_nao_religa(ambiente, capsys):
    assert cli.main(["iniciar", "a"]) == 0
    assert ambiente()["a"]["restart_time"] == 5 and "já está no PM2" in capsys.readouterr().out


def test_adicionar_valida_e_respeita_ativo_false(ambiente, capsys):
    assert cli.main(["adicionar", "c"]) == 1 and "ativo" in capsys.readouterr().out
    assert cli.main(["adicionar", "zz"]) == 1
    assert cli.main(["adicionar", "b"]) == 0 and "b" in ambiente()


def test_recarregar_exige_confirmacao_e_remover_protege(ambiente, capsys):
    assert cli.main(["recarregar"]) == 1 and "RELIGA" in capsys.readouterr().out
    assert cli.main(["remover", "a"]) == 1 and "a" in ambiente()
    assert cli.main(["remover", "a", "--forcar"]) == 0 and "a" not in ambiente()


def test_validar_e_status(ambiente, capsys):
    assert cli.main(["validar"]) == 0
    assert cli.main(["status"]) == 0
    saida = capsys.readouterr().out
    assert "AUSENTE" in saida and "supervisor iniciar b" in saida and "PM2 SIMULADO" in saida
