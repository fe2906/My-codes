"""Regras puras: idade do batimento, nível do serviço e transições de incidente."""
import datetime as dt
import time

from supervisor_servicos import regras as R

AGORA = time.time()
COM_BAT = {"nome": "bot", "batimento": {"tipo": "cliente", "max_min": 5, "tolerancia_inicio_min": 5}}
ONLINE = {"status": "online", "inicio_ms": (AGORA - 3600) * 1000, "reinicios": 0}


def test_parametros_e_tolerancia_padrao():
    assert R.parametros_batimento({}) == R.ParamBatimento("nenhum", 5.0, 5.0)
    assert R.parametros_batimento({"batimento": {"tipo": "cliente", "max_min": 10}}).tolerancia_min == 10
    p = R.parametros_batimento({"batimento": {"tipo": "cliente", "max_min": 2}})
    assert p.tolerancia_min == 5                                  # nunca menos de 5 min para subir


def test_batimento_vencido_e_inicio():
    p = R.ParamBatimento("cliente", 5, 5)
    assert not R.batimento_vencido(299, p) and R.batimento_vencido(301, p)
    assert not R.batimento_vencido(None, p)                       # nunca bateu não é "vencido": é outro caso
    assert R.no_inicio({"inicio_ms": (AGORA - 60) * 1000}, p, AGORA)
    assert not R.no_inicio(ONLINE, p, AGORA)
    assert not R.no_inicio({"inicio_ms": None}, p, AGORA)


def test_nivel_servico():
    s = COM_BAT
    assert R.nivel_servico(s, None, None, AGORA)[0] == "critico"
    assert R.nivel_servico(s, None, None, AGORA, pm2_ok=False) == ("desconhecido", "PM2 sem leitura recente")
    assert R.nivel_servico(s, {"status": "stopped"}, None, AGORA)[0] == "parado"
    assert R.nivel_servico(s, {"status": "errored"}, None, AGORA)[0] == "critico"
    assert R.nivel_servico(s, {"status": "launching"}, None, AGORA) == ("aviso", "Religando (PM2)")
    assert R.nivel_servico(s, {"status": "waiting restart"}, None, AGORA)[0] == "grave"
    assert R.nivel_servico(s, ONLINE, {"ts": AGORA - 20, "estado": "ok"}, AGORA) == ("ok", "No ar")
    assert R.nivel_servico(s, ONLINE, {"ts": AGORA - 20, "estado": "processando"}, AGORA)[1] == "Trabalhando agora"
    nivel, txt = R.nivel_servico(s, ONLINE, {"ts": AGORA - 600, "estado": "ok"}, AGORA)
    assert nivel == "grave" and "Sem sinal" in txt
    recem = {"status": "online", "inicio_ms": (AGORA - 60) * 1000}
    assert R.nivel_servico(s, recem, None, AGORA) == ("aviso", "Iniciando")
    assert R.nivel_servico(s, ONLINE, None, AGORA) == ("grave", "Sem batimento")
    assert R.nivel_servico(s, ONLINE, {"ts": AGORA - 5, "estado": "aguardando_acao"}, AGORA)[0] == "critico"
    assert R.nivel_servico(s, ONLINE, {"ts": AGORA - 5, "estado": "degradado"}, AGORA)[0] == "aviso"
    assert R.nivel_servico({"batimento": {"tipo": "nenhum"}}, ONLINE, None, AGORA)[0] == "ok"


def _tipos(lista):
    return [a.tipo for a in lista]


def test_transicoes_basicas():
    d = R.avaliar_servico(COM_BAT, None, None, None, AGORA, 0)
    assert _tipos(d.abrir) == ["ausente"] and "supervisor iniciar bot" in d.abrir[0].texto
    d = R.avaliar_servico(COM_BAT, ONLINE, 30, "ok", AGORA, 0)
    assert not d.abrir and d.religar is None and set(d.fechar) >= {"ausente", "instavel", "sem_batimento", "travado"}
    d = R.avaliar_servico(COM_BAT, ONLINE, 600, "ok", AGORA, 0)
    assert d.religar and "travado" in d.religar and "travado" not in d.fechar
    d = R.avaliar_servico(COM_BAT, ONLINE, None, None, AGORA, 0)
    assert _tipos(d.abrir) == ["sem_batimento"]
    d = R.avaliar_servico(COM_BAT, ONLINE, 10, "aguardando_acao", AGORA, 0)
    assert _tipos(d.abrir) == ["acao"] and d.abrir[0].nivel == "critico" and d.religar is None


def test_tolerancia_de_partida_nao_cobra_batimento():
    recem = {"status": "online", "inicio_ms": (AGORA - 60) * 1000}
    d = R.avaliar_servico(COM_BAT, recem, None, None, AGORA, 0)
    assert not d.abrir and d.religar is None


def test_errored_religa_e_instavel():
    d = R.avaliar_servico(COM_BAT, {"status": "errored", "inicio_ms": (AGORA - 3600) * 1000}, None, None, AGORA, 0)
    assert d.religar == "entrou em erro no PM2"
    d = R.avaliar_servico(COM_BAT, ONLINE, 10, "ok", AGORA, reinicios_ultima_hora=4, limite_instavel=4)
    assert _tipos(d.abrir) == ["instavel"] and "instavel" not in d.fechar
    d = R.avaliar_servico(COM_BAT, ONLINE, 10, "ok", AGORA, reinicios_ultima_hora=2, limite_instavel=4)
    assert "instavel" not in d.fechar and not d.abrir             # histerese: só fecha com 0 na última hora


def test_sem_batimento_recuperado_fecha_travado():
    """No original, o 'errored' de um serviço sem batimento abria um incidente que nunca fechava."""
    sem = {"nome": "legado", "batimento": {"tipo": "nenhum"}}
    d = R.avaliar_servico(sem, ONLINE, None, None, AGORA, 0)
    assert "travado" in d.fechar
    recem = {"status": "online", "inicio_ms": (AGORA - 30) * 1000}
    assert "travado" not in R.avaliar_servico(sem, recem, None, None, AGORA, 0).fechar


def test_parado_de_proposito_encerra_sem_alarde():
    d = R.avaliar_servico(COM_BAT, {"status": "stopped", "inicio_ms": None}, None, None, AGORA, reinicios_ultima_hora=9)
    assert not d.abrir and d.religar is None
    assert set(d.encerrar) == {"sem_batimento", "acao", "travado", "instavel"}


def test_hora_do_dia_e_contador():
    assert R.hora_do_dia("8:30") == dt.time(8, 30) == R.hora_do_dia("08:30")
    assert R.hora_do_dia("25:00") is None and R.hora_do_dia("8h30") is None and R.hora_do_dia(None) is None
    assert R.reinicios_novos(None, 7) == 0 and R.reinicios_novos(3, 7) == 4 and R.reinicios_novos(7, 0) == 0
    assert R.pior(["ok", "aviso", "grave"]) == "grave" and R.pior([]) == "ok"
    assert R.fmt_dur(None) == "n/d" and R.fmt_dur(90) == "2 min" and R.fmt_dur(5400) == "1,5 h"
