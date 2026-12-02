"""Painel: histórico, tarefas, logs, processos com prazo, montagem do status e o servidor HTTP (sem PM2)."""
import datetime as dt
import http.client
import io
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from conftest import proc
from supervisor_servicos.painel import coletas, coletor_isolado, servidor
from supervisor_servicos.painel.contexto import Contexto, Estado
from supervisor_servicos.painel.historico import Historico
from supervisor_servicos.painel.montagem import NOMES_SECAO, calcular_canais, montar
from supervisor_servicos.painel.tarefas import agenda_tarefa, calcular_tarefas, dur_iso
from supervisor_servicos.processo import PRESOS, SEM_JANELA, Estourou, rodar_processo


def ctx_de(tmp_path, runtime, cfg=None, demo=None, inicio=None) -> Contexto:
    return Contexto(cfg=cfg or {}, runtime=runtime, inventario=tmp_path / "inv.json", porta=0, demo=demo,
                    estado=Estado(inicio))


# ---- histórico ---------------------------------------------------------------------------------------
def test_historico_baldes_uptime_e_virada_de_dia(tmp_path):
    h = Historico(tmp_path / "h.json")
    base = dt.datetime(2026, 11, 10, 23, 58)
    h.marcar(base, {"bot": "ok"})
    h.marcar(base + dt.timedelta(minutes=1), {"bot": "critico"})
    h.marcar(base + dt.timedelta(minutes=2), {"bot": "ok"})                # 00:00 do dia seguinte
    h.marcar(base + dt.timedelta(minutes=3), {"bot": "aviso"})
    f = h.faixa("bot", base + dt.timedelta(minutes=3))
    assert len(f["baldes"]) == 48
    ultimo, penultimo = f["baldes"][-1], f["baldes"][-2]
    assert ultimo["t"] == "2026-11-11T00:00" and ultimo["c"] == "y" and ultimo["n"] == {"g": 1, "y": 1}
    assert penultimo["c"] == "r" and penultimo["n"] == {"g": 1, "r": 1}
    assert f["uptime_24h"] == 75.0 and f["minutos_24h"] == 4 and f["baldes"][0]["c"] == "."
    h.salvar()
    h2 = Historico(tmp_path / "h.json")
    assert h2.faixa("bot", base + dt.timedelta(minutes=3))["minutos_24h"] == 4
    assert h2.desde() == "2026-11-10T23:58"


def test_historico_reinicio_no_balde_certo(tmp_path):
    h = Historico(tmp_path / "h.json")
    agora = dt.datetime(2026, 11, 10, 15, 10)
    f = h.faixa("bot", agora, reinicios=[(agora - dt.timedelta(minutes=20)).timestamp()])
    assert f["baldes"][-2]["r"] == 1 and f["baldes"][-1]["r"] == 0 and f["uptime_24h"] is None


@pytest.mark.parametrize("conteudo", ["{isto nao e json", "[1, 2, 3]", '{"dias": [1]}', '{"dias": {"2026-11-10": {"bot": 5}}}'])
def test_historico_corrompido_nao_derruba(tmp_path, conteudo):
    arq = tmp_path / "h.json"
    arq.write_text(conteudo, encoding="utf-8")
    h = Historico(arq)
    assert h.dias == {}
    h.marcar(dt.datetime(2026, 11, 10, 10, 0), {"bot": "ok"})


# ---- tarefas do Agendador -----------------------------------------------------------------------------
def test_agenda_das_tarefas():
    assert dur_iso("PT10M") == 10 and dur_iso("PT1H30M") == 90 and dur_iso("P1D") == 1440 and dur_iso("lixo") is None
    sem = [{"tipo": "MSFT_TaskWeeklyTrigger", "inicio": "2026-11-05T10:00:00", "dias_semana": 62, "habilitado": True}]
    assert agenda_tarefa(sem) == ("dias úteis 10:00", None, {"Weekly"})
    rep = [{"tipo": "MSFT_TaskTimeTrigger", "inicio": "2026-11-05T16:37:00", "repetir": "PT10M"}]
    assert agenda_tarefa(rep)[:2] == ("a cada 10 min", 10)
    assert agenda_tarefa([{"tipo": "MSFT_TaskDailyTrigger", "habilitado": False}])[0] == "sem gatilho ativo"


def test_estado_das_tarefas():
    agora = dt.datetime(2026, 11, 10, 17, 0)
    base = {"estado": "Ready", "gatilhos": [{"tipo": "MSFT_TaskDailyTrigger", "inicio": "2026-11-05T02:30:00"}],
            "proxima": "2026-11-11T02:30:00"}
    rep = [{"tipo": "MSFT_TaskTimeTrigger", "repetir": "PT10M"}]
    win = {"tarefas": [
        {**base, "nome": "falhou", "ultima": "2026-11-10T02:30:01", "resultado": 1},
        {**base, "nome": "desligada", "estado": "Disabled", "ultima": "2026-11-09T02:30:01", "resultado": 0},
        {**base, "nome": "guardiao", "ultima": "2026-11-10T16:20:00", "resultado": 0, "gatilhos": rep,
         "proxima": "2026-11-10T16:30:00"},                                   # a próxima já passou: atrasada
        {**base, "nome": "comercial", "ultima": "2026-11-10T09:00:00", "resultado": 0, "gatilhos": rep,
         "proxima": "2026-11-11T08:00:00"},                                   # fora da janela: não é atrasada
        {**base, "nome": "rodando", "estado": "Running", "ultima": "2026-11-10T16:59:00", "resultado": 267009},
        {**base, "nome": "nunca", "ultima": None, "resultado": 267011},
        {**base, "nome": "caminho", "ultima": "2026-11-10T02:30:01", "resultado": 2147942403},
        {**base, "nome": "logon", "ultima": "2026-11-10T08:00:00", "resultado": 0, "proxima": None,
         "gatilhos": [{"tipo": "MSFT_TaskLogonTrigger"}]},
        {**base, "nome": "semprox", "ultima": "2026-11-10T02:30:00", "resultado": 0, "proxima": None},
        {**base, "nome": "manual_ok", "ultima": "2026-11-10T08:00:00", "resultado": 0, "proxima": None, "gatilhos": []},
    ]}
    t = {x["nome"]: x for x in calcular_tarefas(win, {"falhou": {}, "sumiu": {"resumo": "x"}}, agora)}
    assert (t["falhou"]["nivel"], t["falhou"]["resultado"]) == ("grave", "falhou (código 1)")
    assert t["desligada"]["nivel"] == "parado" and t["comercial"]["nivel"] == "ok"
    assert t["guardiao"]["nivel"] == "grave" and "atrasada" in t["guardiao"]["resultado"]
    assert t["rodando"]["resultado"] == "rodando agora" and t["nunca"]["nivel"] == "desconhecido"
    assert t["caminho"]["nivel"] == "grave" and t["logon"]["nivel"] == "ok"
    assert t["semprox"]["nivel"] == "aviso" and "sem próxima" in t["semprox"]["resultado"]
    assert t["sumiu"]["nivel"] == "grave" and t["manual_ok"]["nivel"] == "ok"
    assert all("acao" not in x for x in t.values())               # o comando da tarefa nunca sai no JSON


# ---- logs do vigia e do guardião ----------------------------------------------------------------------
def test_eventos_dos_logs(runtime):
    runtime.mkdir(parents=True, exist_ok=True)
    agora = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    (runtime / "vigia.log").write_text("\n".join([
        f"{agora},100 | vigia | WARNING | ALERTA [critico] bot parou de responder há 9 min (travado): religado.",
        f"{agora},200 | vigia | WARNING | ALERTA [ok] Resolvido (5 min): bot parou de responder.",
        f"{agora},300 | vigia | WARNING | ALERTA [grave] bot reiniciou 4x na última hora (instável).",
        f"{agora},350 | vigia | WARNING | ALERTA [esquisito] nível desconhecido",
        f"{agora},400 | vigia | INFO | ENCERRADO (parado de propósito, 3 min): bot sem batimento",
        f"{agora},500 | vigia | ERROR | erro no ciclo do vigia",
        "Traceback (most recent call last):",
        "1999-01-01 00:00:00,000 | vigia | WARNING | ALERTA [critico] velho demais",
    ]), encoding="utf-8")
    (runtime / "guardiao.log").write_text(f"{agora} iniciados: a\n{agora} ERRO: timeout\n", encoding="utf-8")
    ev = coletas.eventos_logs(runtime)
    assert [e["nivel"] for e in ev] == ["critico", "ok", "grave", "aviso", "info", "grave", "aviso", "grave"]
    assert ev[1]["texto"].startswith("Resolvido")


# ---- processos com prazo -----------------------------------------------------------------------------
def test_rodar_processo_mata_a_arvore_no_prazo(tmp_path):
    neto = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print('parcial', flush=True); time.sleep(60)")
    t0 = time.time()
    with pytest.raises(Estourou) as e:
        rodar_processo([sys.executable, "-c", neto], prazo=2, chave="teste", pasta=tmp_path)
    assert "passou de 2 s" in str(e.value) and "parcial" in e.value.parcial
    assert time.time() - t0 < 20
    codigo, saida, _ = rodar_processo([sys.executable, "-c", "print('olá')"], prazo=20, chave="teste", pasta=tmp_path)
    assert codigo == 0 and saida.strip() == "olá"


def test_rodar_processo_nao_abre_outro_enquanto_o_preso_vive(tmp_path):
    preso = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], creationflags=SEM_JANELA)
    PRESOS["teste-preso"] = preso
    try:
        with pytest.raises(Estourou, match="ainda está presa"):
            rodar_processo([sys.executable, "-c", "print(1)"], prazo=5, chave="teste-preso", pasta=tmp_path)
    finally:
        preso.kill()
        preso.wait(10)
    codigo, saida, _ = rodar_processo([sys.executable, "-c", "print(2)"], prazo=20, chave="teste-preso", pasta=tmp_path)
    assert codigo == 0 and saida.strip() == "2" and "teste-preso" not in PRESOS


@pytest.mark.skipif(os.name != "nt", reason="checagem de processo por API do Windows")
def test_pid_que_nao_e_node_nao_conta_como_daemon():
    exe = os.path.basename(sys.executable)
    assert coletas._processo_e(os.getpid(), exe) is True
    assert coletas._processo_e(os.getpid(), "node.exe") is False
    assert coletas._processo_e(999999, "node.exe") is False


# ---- coletas -----------------------------------------------------------------------------------------
def test_modo_demo_le_pm2_e_agendador_de_arquivo(tmp_path, runtime):
    demo = tmp_path / "demo"
    demo.mkdir()
    (demo / "pm2_jlist.json").write_text(json.dumps([proc("a")]), encoding="utf-8")
    (demo / "tarefas.json").write_text(json.dumps({"tarefas": {"nome": "t"}, "vpn": []}), encoding="utf-8")
    ctx = ctx_de(tmp_path, runtime, demo=demo)
    assert list(coletas.coletar_pm2(ctx)) == ["a"]
    assert coletas.coletar_windows(ctx)["tarefas"] == [{"nome": "t"}]   # lista de 1 item que o PowerShell desfaz


def test_coletar_arquivos_aproveita_o_que_chegou(tmp_path, runtime, monkeypatch):
    ctx = ctx_de(tmp_path, runtime)
    ctx.estado.por("arquivos", {"inventario": {"servicos": []}, "estados": {"velho": {}}})
    linhas = "\n".join([json.dumps({"secao": "inventario", "dados": {"servicos": [{"nome": "x"}]}, "erro": None, "ms": 5}),
                        "lixo que não é json"])

    def falso(*_a, **_k):
        raise Estourou("python.exe passou de 45 s", linhas)

    monkeypatch.setattr(coletas, "rodar_processo", falso)
    r = coletas.coletar_arquivos(ctx)
    assert r["inventario"] == {"servicos": [{"nome": "x"}]}
    assert r["estados"] == {"velho": {}} and "45 s" in r["erros"]["estados"]   # não chegou: mantém o anterior


def test_coletor_isolado_nao_expoe_env(tmp_path):
    inv = tmp_path / "inv.json"
    inv.write_text(json.dumps({"servicos": [{"nome": "a", "env": {"API_TOKEN": "%X%"}, "pasta": "."}]}), encoding="utf-8")
    estado = tmp_path / "estado.json"
    estado.write_text(json.dumps({"ultima": "2026-12-01T10:00:00"}), encoding="utf-8")
    cfg = tmp_path / "painel.json"
    cfg.write_text(json.dumps({"servicos": {"a": {"ultima_execucao": {"arquivo": str(estado), "campo": "ultima"}},
                                            "b": {"ultimo_envio": {"arquivo": "nao_existe.json", "campo": "x"}}}}))
    buf = io.StringIO()
    with redirect_stdout(buf):
        coletor_isolado.main(["--inventario", str(inv), "--config", str(cfg), "--runtime", str(tmp_path), "--raiz", str(tmp_path)])
    saida = {x["secao"]: x for x in map(json.loads, buf.getvalue().splitlines())}
    assert "env" not in saida["inventario"]["dados"]["servicos"][0]
    assert saida["estados"]["dados"]["a"]["ultima_execucao"] == "2026-12-01T10:00:00"
    assert saida["estados"]["dados"]["b"]["ultimo_envio"] is None and "ultimo_envio_erro" in saida["estados"]["dados"]["b"]


# ---- montagem do status ------------------------------------------------------------------------------
def test_recem_ligado_mostra_carregando(tmp_path, runtime):
    d = montar(ctx_de(tmp_path, runtime))
    assert d["geral"]["titulo"] == "Carregando os dados…" and d["geral"]["nivel"] == "desconhecido"
    assert [s["nivel"] for s in d["servicos"]] == ["desconhecido"]          # só o vigia, sem afirmar nada
    assert d["numeros"]["bots_no_ar"] is None and d["numeros"]["mensagens_hoje"] is None


def test_dado_velho_vira_problema(tmp_path, runtime):
    ctx = ctx_de(tmp_path, runtime, inicio=time.time() - 3600)
    for s in NOMES_SECAO:
        ctx.estado.intervalo[s] = 60
        ctx.estado.por(s, [] if s == "infra" else {})
        ctx.estado.quando[s] = time.time() - 3000
    d = montar(ctx)
    textos = " | ".join(p["texto"] for p in d["geral"]["problemas"])
    assert d["geral"]["titulo"] != "Tudo funcionando" and d["geral"]["nivel"] == "critico"
    assert "PM2: sem leitura recente" in textos and "Agendador do Windows: sem leitura recente" in textos


def test_montagem_completa(tmp_path, runtime):
    agora = time.time()
    hoje = dt.datetime.now().isoformat(timespec="seconds")
    cfg = {"servicos": {"a": {"titulo": "Bot A", "depende_de": ["banco"]}}, "infra": []}
    ctx = ctx_de(tmp_path, runtime, cfg=cfg, inicio=agora - 3600)
    ctx.estado.por("pm2", {"a": {"status": "online", "inicio_ms": (agora - 3600) * 1000, "reinicios": 0, "memoria_mb": 30},
                           "supervisor-vigia": {"status": "online", "inicio_ms": (agora - 3600) * 1000}})
    ctx.estado.por("arquivos", {"inventario": {"servicos": [{"nome": "a", "batimento": {"tipo": "cliente"}}]}, "estados": {}})
    ctx.estado.por("local", {
        "batimentos": {"a": {"ts": agora - 10, "estado": "ok", "info": {}},
                       "supervisor-vigia": {"ts": agora - 10, "estado": "ok", "info": {}}},
        "vigia": {"incidentes": [], "reinicios": {"a": [agora - 100]},
                  "canais": [{"nome": "registro", "tipo": "log", "ativo": True, "configurado": True},
                             {"nome": "email", "tipo": "email", "ativo": True, "configurado": False, "motivo": "falta X"},
                             {"nome": "chat", "tipo": "webhook", "ativo": False, "motivo": "desativado no inventário"}]},
        "eventos": [],
        "entregas": [{"quando": hoje, "id": "m1", "origem": "a", "servico": "a", "nivel": "info", "assunto": "pronto",
                      "canal": "registro", "tipo": "log", "ok": True}]})
    d = montar(ctx)
    a = next(s for s in d["servicos"] if s["nome"] == "a")
    assert a["nivel"] == "ok" and a["titulo"] == "Bot A" and a["depende_de"] == ["banco"]
    assert a["envia_mensagens"] and a["mensagens_hoje"] == 1 and a["ultimo_envio"] == hoje and a["reinicios_24h"] == 1
    assert d["numeros"]["mensagens_por_origem"] == {"Bot A": 1} and d["numeros"]["reinicios_24h"] == 1
    canais = {c["nome"]: c for c in d["canais"]}
    assert canais["registro"]["nivel"] == "ok" and canais["registro"]["enviados_hoje"] == 1
    assert canais["email"]["nivel"] == "aviso" and canais["chat"]["nivel"] == "parado"
    assert any("Canal de alerta email" in p["texto"] for p in d["geral"]["problemas"])
    assert any(e["origem"] == "Entrega" for e in d["eventos"])


def test_canal_com_entrega_falhando_e_grave():
    dados = {"local": {"vigia": {"canais": [{"nome": "w", "tipo": "webhook", "ativo": True, "configurado": True}]},
                       "entregas": [{"quando": "2026-12-02T10:00:00", "canal": "w", "ok": True},
                                    {"quando": "2026-12-02T11:00:00", "canal": "w", "ok": False, "erro": "HTTP 500"}]}}
    c = calcular_canais(dados, dt.datetime(2026, 12, 2, 12, 0))[0]
    assert c["nivel"] == "grave" and "HTTP 500" in c["texto"] and c["ultimo_ok"] == "2026-12-02T10:00:00"


# ---- servidor HTTP -----------------------------------------------------------------------------------
def _get(porta, caminho, host=None):
    con = http.client.HTTPConnection("127.0.0.1", porta, timeout=10)
    try:
        con.request("GET", caminho, headers={"Host": host or f"127.0.0.1:{porta}"})
        r = con.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        con.close()


def test_servidor_so_leitura_e_protegido(tmp_path, runtime):
    ctx = ctx_de(tmp_path, runtime)
    srv = servidor.criar_servidor(ctx, tentativas=1)
    ctx.porta = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    try:
        assert _get(ctx.porta, "/vivo")[0] == 200
        assert _get(ctx.porta, "/vivo", host="exemplo.com")[0] == 403        # DNS rebinding
        status, cab, corpo = _get(ctx.porta, "/")
        assert status == 200 and "default-src 'none'" in cab["Content-Security-Policy"] and b"<html" in corpo
        status, _, corpo = _get(ctx.porta, "/api/status")
        assert status == 200 and "geral" in json.loads(corpo)
        assert _get(ctx.porta, "/saude")[0] == 200
        assert _get(ctx.porta, "/api/religar")[0] == 404                     # não existe rota que age
    finally:
        srv.shutdown()
        srv.server_close()
