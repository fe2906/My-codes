"""Guardião: só inicia o que falta, nunca age às cegas e respeita o vigia parado."""
import json

from conftest import proc
from supervisor_servicos import caminhos, guardiao
from supervisor_servicos.util import gravar_json_atomico

SERVICOS = [{"nome": "a", "script": "a.py", "batimento": {"tipo": "cliente"}},
            {"nome": "b", "script": "b.py", "batimento": {"tipo": "cliente"}}]


def test_inicia_so_o_que_falta(pm2_sim, inventario_arq, relogio):
    arq = inventario_arq([dict(s) for s in SERVICOS])
    pm = pm2_sim([proc("a", inicio=relogio.t - 3600, reinicios=2), proc(caminhos.NOME_VIGIA, inicio=relogio.t - 60)])
    notas = guardiao.executar(pm, arq, agora=relogio)
    assert ("iniciar", ("b",)) in pm.chamadas and notas == ["iniciados: b"]
    assert pm.processos()["a"]["reinicios"] == 2                  # quem já rodava não foi religado
    assert "iniciados: b" in caminhos.log_guardiao().read_text(encoding="utf-8")


def test_falha_ao_ler_o_pm2_nao_inicia_nada(pm2_sim, inventario_arq, relogio):
    arq = inventario_arq([dict(s) for s in SERVICOS])
    pm = pm2_sim([])
    pm.arquivo.write_text("lixo", encoding="utf-8")
    notas = guardiao.executar(pm, arq, agora=relogio)
    assert not [c for c in pm.chamadas if c[0] == "iniciar"]
    assert notas[0].startswith("ERRO: não consegui ler a lista do PM2")


def test_servico_com_erro_no_inventario_nao_sobe(pm2_sim, inventario_arq, relogio):
    ruim = {"nome": "c", "script": "c.py", "python": "%NAO_EXISTE_NUNCA%\\python.exe"}
    arq = inventario_arq([dict(SERVICOS[0]), ruim])
    pm = pm2_sim([proc(caminhos.NOME_VIGIA, inicio=relogio.t - 60)])
    notas = guardiao.executar(pm, arq, agora=relogio)
    assert ("iniciar", ("a",)) in pm.chamadas
    assert any("não iniciados: c" in n for n in notas)


def test_inventario_quebrado_so_garante_o_vigia(pm2_sim, tmp_path, relogio):
    arq = tmp_path / "quebrado.json"
    arq.write_text("{", encoding="utf-8")
    pm = pm2_sim([])
    notas = guardiao.executar(pm, arq, agora=relogio)
    assert ("iniciar", (caminhos.NOME_VIGIA,)) in pm.chamadas and notas[0].startswith("ERRO: inventário inválido")


def test_vigia_mudo_e_religado_mas_parado_e_respeitado(pm2_sim, inventario_arq, relogio):
    arq = inventario_arq([])
    pm = pm2_sim([proc(caminhos.NOME_VIGIA, inicio=relogio.t - 3600)])
    gravar_json_atomico(caminhos.pasta_batimentos() / f"{caminhos.NOME_VIGIA}.json", {"ts": relogio.t - 600})
    guardiao.executar(pm, arq, agora=relogio)
    assert ("reiniciar", caminhos.NOME_VIGIA) in pm.chamadas
    lista = json.loads(pm.arquivo.read_text())
    lista[0]["pm2_env"]["status"] = "stopped"
    pm.arquivo.write_text(json.dumps(lista))
    pm.chamadas.clear()
    guardiao.executar(pm, arq, agora=relogio)
    assert ("reiniciar", caminhos.NOME_VIGIA) not in pm.chamadas  # parado de propósito: não mexe


def test_regra_do_vigia_mudo():
    agora = 1_000_000.0
    online = {"status": "online", "inicio_ms": (agora - 3600) * 1000}
    assert guardiao.vigia_precisa_religar({"ts": agora - 400}, online, agora)
    assert not guardiao.vigia_precisa_religar({"ts": agora - 100}, online, agora)
    assert guardiao.vigia_precisa_religar(None, online, agora)    # online há 1 h e nunca bateu
    assert not guardiao.vigia_precisa_religar(None, {"status": "online", "inicio_ms": (agora - 60) * 1000}, agora)
    assert not guardiao.vigia_precisa_religar({"ts": 0}, {"status": "stopped"}, agora)
    assert guardiao.vigia_precisa_religar({"ts": agora}, {"status": "errored"}, agora)
    assert not guardiao.vigia_precisa_religar(None, None, agora)  # ausente: entra em 'faltando'
    assert guardiao.faltando(["a", "b", "c"], {"b": {}}) == ["a", "c"]
