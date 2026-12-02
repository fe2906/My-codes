"""Leitura do 'pm2 jlist', PM2 simulado e a biblioteca que os bots usam."""
import json

import pytest

from conftest import proc
from supervisor_servicos import caminhos, cliente
from supervisor_servicos.pm2 import ErroPM2, interpretar_jlist
from supervisor_servicos.util import ler_json_obj


def test_jlist_com_linhas_do_pm2_antes():
    lista = json.dumps([proc("a", reinicios=3), {"sem": "nome"}, "lixo"])
    texto = "[PM2] Spawning PM2 daemon with pm2_home=x\n[PM2] PM2 Successfully daemonized\n" + lista + "\n"
    p = interpretar_jlist(texto)
    assert list(p) == ["a"] and p["a"]["reinicios"] == 3 and p["a"]["memoria_mb"] == 10.0
    assert interpretar_jlist("[]") == {}                          # PM2 vazio de verdade


@pytest.mark.parametrize("texto", ["", "[PM2][ERROR] Daemon not responding", "node não é reconhecido", "{}"])
def test_jlist_ilegivel_e_erro_nunca_lista_vazia(texto):
    with pytest.raises(ErroPM2):
        interpretar_jlist(texto)


def test_pm2_simulado(pm2_sim, relogio):
    pm = pm2_sim([proc("a", inicio=relogio.t - 100)])
    relogio.avancar(50)
    assert pm.reiniciar("a") == (True, "ok")
    a = pm.processos()["a"]
    assert a["reinicios"] == 1 and a["inicio_ms"] == int(relogio.t * 1000)
    pm.iniciar(["b"])
    pm.parar("a")
    assert pm.processos()["a"]["status"] == "stopped" and pm.processos()["b"]["status"] == "online"
    assert pm.reiniciar("zzz")[0] is False


def test_criar_pm2_em_modo_demo(monkeypatch, tmp_path):
    from supervisor_servicos.pm2 import PM2, PM2Simulado, criar_pm2
    assert isinstance(criar_pm2(), PM2)
    monkeypatch.setenv("SUPERVISOR_DEMO", str(tmp_path))
    assert isinstance(criar_pm2(), PM2Simulado)


def test_batimento_grava_e_respeita_intervalo_minimo(relogio):
    cliente.batimento("processando", servico="bot-t1", pedido=3)
    d = ler_json_obj(caminhos.pasta_batimentos() / "bot-t1.json")
    assert d["estado"] == "processando" and d["info"] == {"pedido": 3}
    cliente.batimento("processando", servico="bot-t1", pedido=4)  # mesmo estado em menos de 10 s: não regrava
    assert ler_json_obj(caminhos.pasta_batimentos() / "bot-t1.json")["info"] == {"pedido": 3}
    cliente.batimento("degradado", servico="bot-t1")              # mudou o estado: grava na hora
    assert ler_json_obj(caminhos.pasta_batimentos() / "bot-t1.json")["estado"] == "degradado"


def test_cliente_nunca_derruba_o_bot(monkeypatch, tmp_path):
    arquivo = tmp_path / "nao_e_pasta"
    arquivo.write_text("x")
    monkeypatch.setenv("SUPERVISOR_RUNTIME", str(arquivo))       # runtime impossível de criar
    cliente.batimento("ok", servico="bot-t2", minimo_seg=0)
    cliente.alerta("x", servico="bot-t2")
    cliente.notificar("x", servico="bot-t2")
    cliente.registrar_uso("m", 1, 1, servico="bot-t2")


def test_alerta_notificar_e_uso(monkeypatch):
    monkeypatch.setenv("SUPERVISOR_SERVICO", "bot-t3")
    cliente.alerta("API fora", nivel="inexistente")
    cliente.notificar("pronto", assunto="Relatório")
    pedidos = [ler_json_obj(a) for a in caminhos.pasta_fila_alertas().glob("*.json")]
    alerta = next(p for p in pedidos if p["nivel"] != "info")
    aviso = next(p for p in pedidos if p["nivel"] == "info")
    assert alerta["servico"] == "bot-t3" and alerta["nivel"] == "grave" and alerta["chave"] == "bot-t3:API fora"
    assert aviso["assunto"] == "Relatório" and len(pedidos) == 2
    cliente.registrar_uso("modelo-x", entrada=10, saida=5)
    linhas = list(caminhos.pasta_uso().glob("bot-t3_*.jsonl"))
    assert len(linhas) == 1 and json.loads(linhas[0].read_text(encoding="utf-8"))["saida"] == 5
