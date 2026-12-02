"""
Demonstração em 1 clique, SEM PM2 e sem agendar nada.

  1. gera um estado SINTÉTICO numa pasta temporária (histórico de 24 h, reinícios, entregas, consumo de API,
     tarefas do Agendador): os números servem só para exercitar o painel;
  2. simula o PM2 (PM2Simulado: um arquivo JSON no formato do 'pm2 jlist') e os bots de exemplo, usando as
     funções dos próprios bots (o coletor grava CSV; o relatório lê o CSV e manda o resumo);
  3. roda o vigia DE VERDADE a cada 20 s contra o PM2 simulado: ele detecta o job instável, religa quando trava,
     abre e fecha incidentes e entrega os alertas (só canais que gravam arquivo: nenhum e-mail ou webhook sai);
  4. sobe o painel em http://127.0.0.1:<porta> e abre o navegador.

    python exemplos/demo/demo.py [--porta 8799] [--pasta DIR] [--sem-navegador] [--duracao SEG]
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import logging
import os
import random
import shutil
import socket
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

RAIZ = Path(os.path.abspath(__file__)).parents[2]
MARCA = ".demo-service-supervisor"
PORTA_FONTE = 8798                    # a "fonte de preços" do painel.example.json
log = logging.getLogger("demo")


def preparar_ambiente(pasta: Path, porta: int) -> None:
    os.environ["SUPERVISOR_RUNTIME"] = str(pasta / "runtime")
    os.environ["SUPERVISOR_DEMO"] = str(pasta / "pm2")
    os.environ["SUPERVISOR_INVENTARIO"] = str(RAIZ / "config" / "servicos.example.json")
    os.environ["SUPERVISOR_PAINEL_CONFIG"] = str(RAIZ / "config" / "painel.example.json")
    os.environ["SUPERVISOR_PAINEL_PORTA"] = str(porta)
    os.environ.pop("SUPERVISOR_SERVICO", None)
    if str(RAIZ / "src") not in sys.path:
        sys.path.insert(0, str(RAIZ / "src"))


def carregar_bot(nome: str):
    spec = importlib.util.spec_from_file_location(f"bot_{nome}", RAIZ / "exemplos" / "bots" / f"{nome}.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def limpar(pasta: Path) -> None:
    """Só apaga uma pasta criada pela própria demonstração (tem o arquivo-marca)."""
    if pasta.exists() and any(pasta.iterdir()):
        if not (pasta / MARCA).exists():
            raise SystemExit(f"{pasta} já existe e não foi criada pela demonstração: escolha outra com --pasta")
        for filho in ("runtime", "pm2"):
            shutil.rmtree(pasta / filho, ignore_errors=True)
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / MARCA).write_text("pasta gerada por exemplos/demo/demo.py; pode apagar\n", encoding="utf-8")


# ---- estado sintético ---------------------------------------------------------------------------------
def _proc(nome: str, status: str, inicio: float, reinicios: int, mem_mb: float, pid: int) -> dict:
    return {"name": nome, "pid": pid, "monit": {"memory": int(mem_mb * 1048576), "cpu": 0.4},
            "pm2_env": {"status": status, "pm_uptime": int(inicio * 1000), "restart_time": reinicios}}


def gerar_estado(pasta: Path, agora: float, rng: random.Random) -> None:
    from supervisor_servicos import caminhos
    from supervisor_servicos.util import anexar_linha, gravar_json_atomico

    rt = caminhos.pasta_runtime()
    hoje = dt.date.fromtimestamp(agora)
    t5h = dt.datetime.combine(hoje, dt.time(5, 0)).timestamp()
    if t5h > agora:
        t5h -= 86400
    procs = [
        _proc("coletor-precos", "online", agora - 2.3 * 86400, 1, 48, 41001),
        _proc("relatorio-diario", "online", t5h, 3, 61, 41002),       # reinício preventivo diário às 05:00
        _proc("job-instavel", "online", agora - 240, 10, 33, 41003),
        _proc("supervisor-painel", "online", agora - 2.3 * 86400, 0, 52, 41004),
        _proc("supervisor-vigia", "online", agora - 2.3 * 86400, 0, 39, 41005),
    ]
    gravar_json_atomico(pasta / "pm2" / "pm2_jlist.json", procs, indent=1)
    for nome in ("supervisor-painel", "supervisor-vigia"):      # "no ar há 2,3 d": já vinham batendo
        gravar_json_atomico(rt / "batimentos" / f"{nome}.json", {"servico": nome, "estado": "ok", "ts": agora,
                                                                 "quando": dt.datetime.fromtimestamp(agora).isoformat(timespec="seconds")})

    # reinícios: 5 numa hora há ~6 h (incidente já resolvido), 1 religamento do vigia há ~2 h e 4 na última hora
    rein_job = [agora - m * 60 for m in (355, 348, 340, 331, 325, 123, 50, 38, 21, 9)]
    estado = {"incidentes": {}, "religado_em": {"job-instavel": agora - 123 * 60},
              "contagem_pm2": {p["name"]: p["pm2_env"]["restart_time"] for p in procs if p["name"] != "supervisor-vigia"},
              "reinicios": {"job-instavel": rein_job, "relatorio-diario": [t5h]}, "fila_enviada": {}}
    if dt.datetime.fromtimestamp(agora).time() >= dt.time(8, 30):
        estado["ultimo_resumo"] = hoje.isoformat()
    gravar_json_atomico(rt / "estado_vigia.json", estado, indent=1)

    # histórico por minuto (24 h) com os mesmos episódios
    def codigo(svc: str, t: float) -> str:
        idade = (agora - t) / 60
        if svc == "job-instavel":
            if 325 <= idade <= 358:
                return "r" if int(idade) % 7 < 2 else "y"
            if 121 <= idade <= 125:
                return "o"
            if idade <= 52 and int(idade) % 12 == 0:
                return "r"
        if svc == "relatorio-diario" and 0 <= (t - t5h) < 120:
            return "y"
        return "g"

    dias: dict[str, dict[str, list[str]]] = {}
    inicio = int(agora // 60 * 60) - 24 * 3600
    for t in range(inicio, int(agora // 60 * 60), 60):
        d = dt.datetime.fromtimestamp(t)
        dia = dias.setdefault(d.date().isoformat(), {})
        for p in procs:
            linha = dia.setdefault(p["name"], ["."] * 1440)
            linha[d.hour * 60 + d.minute] = codigo(p["name"], t)
    gravar_json_atomico(rt / "painel" / "historico.json",
                        {"versao": 1, "dias": {k: {s: "".join(v) for s, v in x.items()} for k, x in dias.items()}})

    # entregas e o log do vigia com os mesmos episódios
    def instante(m: float) -> str:
        return dt.datetime.fromtimestamp(agora - m * 60).isoformat(timespec="seconds")

    def logar(m: float, nivel: str, texto: str) -> None:
        q = dt.datetime.fromtimestamp(agora - m * 60)
        anexar_linha(rt / "vigia.log", f"{q:%Y-%m-%d %H:%M:%S},000 | vigia | WARNING | ALERTA [{nivel}] {texto}")

    def entregar(m: float, origem: str, servico: str, nivel: str, assunto: str, canais, resolvido=False) -> None:
        mid = f"{rng.getrandbits(40):010x}"
        for canal, tipo in canais:
            anexar_linha(rt / "entregas.jsonl", json.dumps({
                "quando": instante(m), "id": mid, "origem": origem, "servico": servico, "nivel": nivel,
                "resolvido": resolvido, "assunto": assunto, "canal": canal, "tipo": tipo, "ok": True, "erro": None},
                ensure_ascii=False))

    ambos = [("registro", "log"), ("caixa-de-saida", "arquivo")]
    minutos_ontem_18h = (agora - (dt.datetime.combine(hoje, dt.time(18, 0)).timestamp() - 86400)) / 60
    entregar(minutos_ontem_18h, "relatorio-diario", "relatorio-diario", "info",
             f"[supervisor] relatorio-diario: Relatório diário {hoje - dt.timedelta(days=1):%d/%m}", [ambos[0]])
    txt = "job-instavel reiniciou 4x na última hora (instável)."
    logar(352, "grave", txt)
    entregar(352, "vigia", "job-instavel", "grave", f"[supervisor] GRAVE · job-instavel: {txt}", ambos)
    logar(290, "ok", f"Resolvido (1,0 h): {txt}")
    entregar(290, "vigia", "job-instavel", "grave", f"[supervisor] RESOLVIDO · job-instavel: Resolvido (1,0 h): {txt}",
             ambos, resolvido=True)
    txt = "job-instavel parou de responder há 2 min (travado): religado automaticamente."
    logar(123, "critico", txt)
    entregar(123, "vigia", "job-instavel", "critico", f"[supervisor] CRÍTICO · job-instavel: {txt}", ambos)
    logar(118, "ok", f"Resolvido (5 min): {txt}")
    entregar(118, "vigia", "job-instavel", "critico", f"[supervisor] RESOLVIDO · job-instavel: Resolvido (5 min): {txt}",
             ambos, resolvido=True)
    if "ultimo_resumo" in estado:
        m = (agora - dt.datetime.combine(hoje, dt.time(8, 30)).timestamp()) / 60
        logar(m, "info", "Resumo do dia")
        entregar(m, "vigia", "supervisor-vigia", "info", "[supervisor] resumo do dia", [ambos[0]])
    q = dt.datetime.fromtimestamp(agora - 22 * 3600)
    anexar_linha(rt / "guardiao.log", f"{q:%Y-%m-%d %H:%M:%S} iniciados: job-instavel")

    # consumo de API (30 dias): triagem no modelo rápido + texto no modelo grande, às 18:00 de cada dia
    for d in range(30, 0, -1):
        dia = hoje - dt.timedelta(days=d)
        quando = dt.datetime.combine(dia, dt.time(18, 0, 5))
        for modelo, ent, sai, cache in (("modelo-rapido", 3500, 200, 0), ("modelo-grande", 1300, 450, 2400)):
            anexar_linha(rt / "uso" / f"relatorio-diario_{dia:%Y%m%d}.jsonl", json.dumps({
                "ts": quando.timestamp(), "quando": quando.isoformat(timespec="seconds"), "servico": "relatorio-diario",
                "modelo": modelo, "entrada": int(ent * rng.uniform(0.8, 1.2)), "saida": int(sai * rng.uniform(0.8, 1.2)),
                "cache_lido": cache, "cache_escrita": 0}))
    dia = hoje - dt.timedelta(days=3)                      # um modelo fora da tabela: custo aparece como mínimo (≥)
    anexar_linha(rt / "uso" / f"relatorio-diario_{dia:%Y%m%d}.jsonl", json.dumps({
        "ts": agora - 3 * 86400, "quando": dt.datetime.combine(dia, dt.time(18, 1)).isoformat(timespec="seconds"),
        "servico": "relatorio-diario", "modelo": "modelo-experimental", "entrada": 900, "saida": 300,
        "cache_lido": 0, "cache_escrita": 0}))

    # Agendador do Windows simulado
    ult = dt.datetime.fromtimestamp(agora - 180)
    gravar_json_atomico(pasta / "pm2" / "tarefas.json", {
        "tarefas": [
            {"nome": "service-supervisor - guardiao", "estado": "Ready", "ultima": ult.isoformat(timespec="seconds"),
             "resultado": 0, "proxima": (ult + dt.timedelta(minutes=10)).isoformat(timespec="seconds"),
             "gatilhos": [{"tipo": "MSFT_TaskTimeTrigger", "inicio": "2026-01-05T08:00:00", "repetir": "PT10M"},
                          {"tipo": "MSFT_TaskLogonTrigger"}]},
            {"nome": "limpeza-semanal (exemplo)", "estado": "Ready",
             "ultima": dt.datetime.combine(hoje - dt.timedelta(days=(hoje.weekday() + 1) % 7 or 7), dt.time(3, 0)).isoformat(),
             "resultado": 0, "proxima": dt.datetime.combine(hoje + dt.timedelta(days=6 - hoje.weekday() or 7),
                                                             dt.time(3, 0)).isoformat(),
             "gatilhos": [{"tipo": "MSFT_TaskWeeklyTrigger", "inicio": "2026-01-04T03:00:00", "dias_semana": 1}]},
        ],
        "vpn": [{"nome": "VPN corporativa", "descricao": "WireGuard Tunnel", "status": "Disconnected"}],
    }, indent=1)


# ---- simulação ao vivo ----------------------------------------------------------------------------------
def fonte_de_precos(parar: threading.Event) -> None:
    """Abre a porta da 'fonte de preços' para a sonda do painel encontrar algo respondendo."""
    try:
        srv = socket.create_server(("127.0.0.1", PORTA_FONTE))
    except OSError:
        log.warning("porta %s ocupada: a sonda 'Fonte de preços' vai medir o que estiver nela", PORTA_FONTE)
        return
    srv.settimeout(1)
    with srv:
        while not parar.is_set():
            try:
                con, _ = srv.accept()
                con.close()
            except OSError:
                continue


class Simulador:
    def __init__(self, pasta: Path, rng: random.Random):
        from supervisor_servicos.pm2 import PM2Simulado
        self.pm2 = PM2Simulado(pasta / "pm2" / "pm2_jlist.json")
        self.rng = rng
        self.coletor = carregar_bot("coletor_precos")
        self.relatorio = carregar_bot("relatorio_diario")
        self.precos = dict(self.coletor.ATIVOS)
        self.modo, self.ate, self.ultimo_inicio = "ok", time.time() + 75, None

    def preencher_csv(self, n: int = 120) -> None:
        for _ in range(n):
            self.precos = self.coletor.coletar(self.precos, self.rng)
        self.coletor.gravar(self.precos)

    def passo(self) -> None:
        from supervisor_servicos import cliente
        agora_iso = dt.datetime.now().isoformat(timespec="seconds")
        self.precos = self.coletor.coletar(self.precos, self.rng)
        self.coletor.gravar(self.precos)
        cliente.batimento("ok", servico="coletor-precos", minimo_seg=0, ultima_execucao=agora_iso, ativos=len(self.precos))
        cliente.batimento("ok", servico="relatorio-diario", minimo_seg=0, proximo="18:00")
        # job instável: fica ok um tempo e depois cai (o "PM2" religa) ou trava (o vigia religa)
        inicio = (self.pm2.processos().get("job-instavel") or {}).get("inicio_ms")
        if inicio != self.ultimo_inicio:                  # foi religado (pelo "PM2" ou pelo vigia)
            self.ultimo_inicio, self.modo, self.ate = inicio, "ok", time.time() + self.rng.uniform(60, 150)
        if self.modo == "ok":
            cliente.batimento("ok", servico="job-instavel", minimo_seg=0)
            if time.time() > self.ate:
                self.modo = self.rng.choice(("queda", "trava"))
                log.info("job-instavel: simulando %s", self.modo)
        if self.modo == "queda":
            self.pm2.reiniciar("job-instavel")            # o PM2 religa sozinho quem cai

    def relatorio_agora(self) -> None:
        os.environ["SUPERVISOR_SERVICO"] = "relatorio-diario"
        try:
            self.relatorio.gerar(dt.date.today())
        finally:
            os.environ.pop("SUPERVISOR_SERVICO", None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Demonstração do service-supervisor (sem PM2)")
    ap.add_argument("--porta", type=int, default=8799)
    ap.add_argument("--pasta", default=str(Path(tempfile.gettempdir()) / "service-supervisor-demo"))
    ap.add_argument("--sem-navegador", action="store_true")
    ap.add_argument("--duracao", type=float, default=0, help="encerra sozinho depois de N segundos (0 = até Ctrl+C)")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    pasta = Path(os.path.abspath(args.pasta))
    limpar(pasta)
    preparar_ambiente(pasta, args.porta)

    from supervisor_servicos import vigia as V
    from supervisor_servicos.painel import servidor as S
    from supervisor_servicos.painel.contexto import criar_contexto

    V.configurar_log()                                    # vigia.log no runtime da demonstração + console
    rng = random.Random(args.seed)
    gerar_estado(pasta, time.time(), rng)
    sim = Simulador(pasta, rng)
    sim.preencher_csv()
    sim.passo()
    parar = threading.Event()
    threading.Thread(target=fonte_de_precos, args=(parar,), daemon=True).start()

    ctx = criar_contexto()
    ctx.nome = "supervisor-painel"                        # o painel bate de verdade (pede /saude a si mesmo)
    servidor = S.criar_servidor(ctx, tentativas=3)
    if servidor is None:
        log.error("porta %s ocupada: use --porta", args.porta)
        return 1
    S.iniciar_threads(ctx)
    threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
    url = f"http://127.0.0.1:{args.porta}/"
    log.info("painel da demonstração em %s (estado sintético em %s). Ctrl+C encerra.", url, pasta)
    if not args.sem_navegador:
        webbrowser.open(url)

    vig = V.Vigia(pm2=sim.pm2)
    inicio, proximo_vigia, relatorio_feito = time.time(), 0.0, False
    try:
        while not args.duracao or time.time() - inicio < args.duracao:
            sim.passo()
            if time.time() >= proximo_vigia:
                vig.ciclo()
                proximo_vigia = time.time() + 20
            if not relatorio_feito and time.time() - inicio > 12:
                sim.relatorio_agora()                     # o relatório sai pelo vigia, como em produção
                relatorio_feito = True
            time.sleep(10 if not args.duracao else 2)
    except KeyboardInterrupt:
        pass
    finally:
        parar.set()
        servidor.shutdown()
        servidor.server_close()
        ctx.hist.salvar()
        log.info("demonstração encerrada")
    return 0


if __name__ == "__main__":
    sys.exit(main())
