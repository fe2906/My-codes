"""Vigia: ciclo completo com PM2 simulado, relógio controlado e despachante falso."""
import datetime as dt
import json

import pytest

from conftest import proc
from supervisor_servicos import caminhos, cliente
from supervisor_servicos.util import gravar_json_atomico, ler_json_obj
from supervisor_servicos.vigia import RETENTATIVA_SEG, Vigia


class DespFake:
    def __init__(self, ok=True):
        self.msgs, self.ok, self.avisos = [], ok, []

    def enviar(self, msg, fora=frozenset()):
        self.msgs.append(msg)
        return self.ok

    def descrever(self):
        return [{"nome": "fake", "tipo": "log", "ativo": True, "configurado": True}]

    def textos(self):
        return [m.texto for m in self.msgs]


SERVICOS = [
    {"nome": "a", "script": "a.py", "batimento": {"tipo": "cliente", "max_min": 5, "tolerancia_inicio_min": 5}},
    {"nome": "b", "script": "b.py", "batimento": {"tipo": "nenhum"}},
]


def bater(nome, ts, estado="ok"):
    gravar_json_atomico(caminhos.pasta_batimentos() / f"{nome}.json", {"servico": nome, "estado": estado, "ts": ts})


@pytest.fixture
def montar(pm2_sim, inventario_arq, relogio):
    def criar(processos=None, servicos=None, alertas=None, ok=True):
        arq = inventario_arq([dict(s) for s in (servicos or SERVICOS)],
                             alertas or {"repetir_alerta_horas": 4, "reinicios_para_alertar_por_hora": 4})
        pm = pm2_sim(processos if processos is not None else
                     [proc("a", inicio=relogio.t - 3600), proc("b", inicio=relogio.t - 3600)])
        desp = DespFake(ok)
        return Vigia(pm2=pm, despachante=desp, agora=relogio, arq_inventario=arq), pm, desp, arq
    return criar


def test_ciclo_normal_grava_status_e_batimento(montar, relogio):
    vig, _, desp, _ = montar()
    bater("a", relogio.t - 30)
    st = vig.ciclo()
    assert not desp.msgs and not st["incidentes"] and st["pm2_ok"] and st["inventario_ok"]
    assert [li["servico"] for li in st["servicos"]] == ["a", "b"]
    assert ler_json_obj(caminhos.arquivo_status())["canais"][0]["nome"] == "fake"
    assert ler_json_obj(caminhos.pasta_batimentos() / f"{caminhos.NOME_VIGIA}.json")["estado"] == "ok"


def test_travado_religa_com_limite_e_resolve(montar, relogio):
    vig, pm, desp, _ = montar()
    bater("a", relogio.t - 600)                                   # 10 min sem sinal, limite de 5
    vig.ciclo()
    assert ("reiniciar", "a") in pm.chamadas
    assert "a:travado" in vig.estado["incidentes"] and "religado automaticamente" in desp.msgs[-1].texto
    relogio.avancar(400)                                          # passou a tolerância de partida e voltou a bater
    bater("a", relogio.t - 10)
    vig.ciclo()
    assert "a:travado" not in vig.estado["incidentes"] and desp.msgs[-1].resolvido
    bater("a", relogio.t - 1000)                                  # travou de novo antes de 10 min do religamento
    relogio.avancar(60)
    vig.ciclo()
    assert pm.chamadas.count(("reiniciar", "a")) == 1             # limite: 1 religamento a cada 10 min
    relogio.avancar(300)
    vig.ciclo()
    assert pm.chamadas.count(("reiniciar", "a")) == 2


def test_errored_sem_batimento_fecha_depois_de_recuperar(montar, relogio):
    """No original o incidente nunca fechava para serviço com batimento 'nenhum'."""
    vig, pm, desp, _ = montar(processos=[proc("a", inicio=relogio.t - 3600), proc("b", "errored", relogio.t - 3600)])
    bater("a", relogio.t - 10)
    vig.ciclo()
    assert ("reiniciar", "b") in pm.chamadas and "b:travado" in vig.estado["incidentes"]
    relogio.avancar(400)
    bater("a", relogio.t - 10)
    vig.ciclo()
    assert "b:travado" not in vig.estado["incidentes"]
    assert desp.msgs[-1].resolvido and desp.msgs[-1].servico == "b"


def test_alerta_unico_repetido_depois_da_janela(montar, relogio):
    vig, _, desp, _ = montar()                                    # 'a' sem nenhum batimento
    vig.ciclo()
    assert len(desp.msgs) == 1 and "sem mandar batimento" in desp.msgs[0].texto
    relogio.avancar(3 * 3600)
    vig.ciclo()
    assert len(desp.msgs) == 1
    relogio.avancar(3600 + 1)
    vig.ciclo()
    assert len(desp.msgs) == 2 and desp.msgs[1].texto.startswith("(continua há")


def test_parado_de_proposito_encerra_sem_resolvido(montar, relogio):
    vig, pm, desp, _ = montar()
    vig.ciclo()
    assert "a:sem_batimento" in vig.estado["incidentes"]
    pm.parar("a")
    vig.ciclo()
    assert "a:sem_batimento" not in vig.estado["incidentes"]
    assert len(desp.msgs) == 1                                    # nada de "Resolvido" para um bot parado


def test_servico_que_sai_do_inventario_tem_incidente_encerrado(montar, inventario_arq, relogio):
    vig, _, desp, arq = montar()
    vig.ciclo()
    assert "a:sem_batimento" in vig.estado["incidentes"]
    inventario_arq([dict(SERVICOS[1])], arq=arq)
    vig.ciclo()
    assert not any(k.startswith("a:") for k in vig.estado["incidentes"])
    assert "a" not in vig.estado["contagem_pm2"] and len(desp.msgs) == 1


def test_falha_ao_ler_pm2_nao_vira_todos_ausentes(montar, relogio):
    vig, pm, desp, _ = montar()
    bater("a", relogio.t - 10)
    pm.arquivo.write_text("[PM2][ERROR] Daemon not responding", encoding="utf-8")
    vig.ciclo()
    vig.ciclo()
    assert list(vig.estado["incidentes"]) == ["_pm2:leitura"] and len(desp.msgs) == 1
    assert not pm.chamadas                                        # nenhuma ação às cegas
    pm.arquivo.write_text(json.dumps([proc("a", inicio=relogio.t - 3600), proc("b", inicio=relogio.t - 3600)]))
    vig.ciclo()
    assert not vig.estado["incidentes"] and desp.msgs[-1].resolvido


def test_inventario_invalido_segue_com_o_ultimo_valido(montar, relogio):
    vig, _, desp, arq = montar()
    bater("a", relogio.t - 10)
    vig.ciclo()
    arq.write_text('{"servicos": [', encoding="utf-8")            # alguém editando o arquivo
    st = vig.ciclo()
    assert "_inventario:invalido" in vig.estado["incidentes"] and "última versão válida" in desp.msgs[-1].texto
    assert [li["servico"] for li in st["servicos"]] == ["a", "b"] and not st["inventario_ok"]


def test_instavel_com_muitos_reinicios(montar, relogio):
    vig, pm, desp, _ = montar()
    bater("a", relogio.t - 10)
    vig.ciclo()
    lista = json.loads(pm.arquivo.read_text())
    lista[0]["pm2_env"]["restart_time"] = 4
    pm.arquivo.write_text(json.dumps(lista))
    vig.ciclo()
    assert "a:instavel" in vig.estado["incidentes"]
    assert vig.estado["reinicios"]["a"] == [relogio.t] * 4


def test_fila_so_apaga_o_pedido_depois_de_entregue(montar, relogio):
    vig, _, desp, _ = montar(ok=False)
    bater("a", relogio.t - 10)
    cliente.alerta("API fora do ar", servico="a")
    vig.ciclo()
    fila = list(caminhos.pasta_fila_alertas().glob("*.json"))
    assert len(fila) == 1 and desp.msgs[-1].origem == "a"         # nenhum canal entregou: o pedido fica
    desp.ok = True
    relogio.avancar(RETENTATIVA_SEG + 1)
    vig.ciclo()
    assert not list(caminhos.pasta_fila_alertas().glob("*.json"))
    n = len(desp.msgs)
    cliente.alerta("API fora do ar", servico="a")                 # repetido dentro da janela: descartado
    vig.ciclo()
    assert len(desp.msgs) == n and not list(caminhos.pasta_fila_alertas().glob("*.json"))
    relogio.avancar(5 * 3600)
    vig.ciclo()
    assert not vig.estado["fila_enviada"]                         # a memória de repetição é podada


def test_notificar_info_nao_tem_controle_de_repeticao(montar, relogio):
    vig, _, desp, _ = montar()
    bater("a", relogio.t - 10)
    cliente.notificar("Relatório pronto", servico="a")
    cliente.notificar("Relatório pronto", servico="a")
    vig.ciclo()
    assert [m.texto for m in desp.msgs] == ["Relatório pronto", "Relatório pronto"]
    assert all(m.nivel == "info" for m in desp.msgs)


def test_resumo_diario_aceita_hora_sem_zero(montar, relogio):
    """No original, '8:30' fazia o resumo nunca sair (comparação de texto)."""
    relogio.t = dt.datetime.combine(dt.date.today(), dt.time(9, 0)).timestamp()
    vig, _, desp, _ = montar(alertas={"resumo_diario": "8:30"})
    bater("a", relogio.t - 10)
    vig.ciclo()
    assert [m for m in desp.msgs if "resumo" in m.assunto]
    n = len(desp.msgs)
    relogio.avancar(3600)
    bater("a", relogio.t - 10)
    vig.ciclo()
    assert len(desp.msgs) == n


def test_alerta_nao_entregue_e_reenviado(montar, relogio):
    vig, _, desp, _ = montar(ok=False)
    vig.ciclo()
    assert vig.estado["incidentes"]["a:sem_batimento"]["entregue"] is False
    desp.ok = True
    relogio.avancar(RETENTATIVA_SEG + 1)
    vig.ciclo()
    assert vig.estado["incidentes"]["a:sem_batimento"]["entregue"] is True and len(desp.msgs) == 2
