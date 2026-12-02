"""
supervisor: linha de comando (no Windows, supervisor.bat <comando>).

    supervisor status                    estado de todos os serviços (PM2 + vigia)
    supervisor validar                   confere o inventário (pega o que o PM2 não mostraria)
    supervisor logs <serviço> [linhas]   últimas linhas do log de um serviço
    supervisor reiniciar <serviço>       religa um serviço
    supervisor parar <serviço>           para um serviço (o vigia não alerta serviço parado de propósito)
    supervisor iniciar [<serviço>]       sobe um serviço que não está no PM2; sem nome, SÓ os que faltam
    supervisor adicionar <serviço>       valida o bloco novo do inventário e sobe só ele (não religa os outros)
    supervisor remover <serviço>         tira um serviço do PM2 (só ele)
    supervisor recarregar --confirmar    reaplica o inventário inteiro: RELIGA os serviços que já rodam
    supervisor monitor                   monitor ao vivo do PM2 (CPU, memória, logs)
    supervisor testar-alerta             manda uma mensagem de teste por cada canal configurado
    supervisor guardiao                  o que a tarefa agendada roda: garante PM2, serviços e vigia
    supervisor vigia [--uma-vez]         o vigia (o PM2 roda assim)

Com SUPERVISOR_DEMO definido, tudo roda contra um PM2 simulado: nenhum comando real é executado.
"""
from __future__ import annotations

import datetime as dt
import sys
import time

from . import caminhos, guardiao, inventario, vigia
from .notificadores import Despachante, Mensagem
from .pm2 import ErroPM2, criar_pm2
from .regras import ESTADOS_BATIMENTO, uptime_seg
from .util import ler_json_obj


def _carregar() -> dict | None:
    try:
        return inventario.carregar()
    except inventario.InventarioInvalido as e:
        print(f"ERRO: {e}")
        return None


def _processos(pm) -> dict | None:
    """Lista do PM2 ou None (com a explicação). Nenhuma ação é tomada às cegas."""
    try:
        return pm.processos()
    except ErroPM2 as e:
        print(f"\nPM2 NÃO RESPONDEU: {e}\n"
              "Isto NÃO quer dizer que os serviços caíram. Confira o daemon ('pm2 ping') antes de iniciar ou\n"
              "recarregar qualquer coisa: agir às cegas pode religar o que está funcionando.")
        return None


def _batimento(nome: str) -> str:
    d = ler_json_obj(caminhos.pasta_batimentos() / f"{nome}.json")
    if not d:
        return "-"
    try:
        idade = (time.time() - float(d["ts"])) / 60
    except (KeyError, TypeError, ValueError):
        return "-"
    estado = d.get("estado")
    return f"há {idade:.1f} min - {ESTADOS_BATIMENTO.get(estado, estado)}"


def status() -> int:
    inv = _carregar()
    pm = criar_pm2()
    print(f"\nservice-supervisor - {dt.datetime.now():%d/%m/%Y %H:%M}"
          + ("   [PM2 SIMULADO]" if getattr(pm, "simulado", False) else "") + "\n")
    procs = _processos(pm)
    esperados = inventario.nomes_esperados(inv) if inv else [caminhos.NOME_VIGIA]
    print(f"{'serviço':<22}{'PM2':<12}{'no ar há':<10}{'reinícios':<11}{'memória':<10}último sinal - estado")
    print("-" * 90)
    agora = time.time()
    for nome in esperados:
        if procs is None:
            print(f"{nome:<22}{'sem leitura':<12}{'':<31}{_batimento(nome)}")
            continue
        p = procs.get(nome)
        if not p:
            print(f"{nome:<22}{'AUSENTE':<12}-> para subir só ele: supervisor iniciar {nome}")
            continue
        no_ar = "-"
        up = uptime_seg(p, agora)
        if up is not None and p.get("status") == "online":
            no_ar = f"{up / 3600:.1f} h" if up < 86400 else f"{up / 86400:.1f} d"
        mem = f"{p.get('memoria_mb') or 0:.0f} MB"
        print(f"{nome:<22}{str(p.get('status')):<12}{no_ar:<10}{p.get('reinicios', 0):<11}{mem:<10}{_batimento(nome)}")
    for nome in sorted(procs or {}):
        if nome not in esperados and not nome.startswith(caminhos.PREFIXO_MODULO_PM2):
            print(f"{nome:<22}{str(procs[nome].get('status')):<12}(está no PM2, mas não ativo no inventário)")
    st = ler_json_obj(caminhos.arquivo_status())
    if st:
        incidentes = st.get("incidentes") or []
        print(f"\nVigia (atualizado {str(st.get('atualizado', ''))[11:16]}): "
              + ("sem incidentes abertos." if not incidentes else f"{len(incidentes)} incidente(s) aberto(s):"))
        for i in incidentes:
            print(f"  - [{i.get('nivel')}] {i.get('texto')}")
    else:
        print("\nVigia: ainda sem status (ele grava a cada minuto).")
    print()
    return 0


def validar() -> int:
    inv = _carregar()
    if inv is None:
        return 1
    problemas = inventario.validar(inv)
    print(f"Inventário: {caminhos.arquivo_inventario()}")
    for p in problemas:
        print(f"  {p}")
    erros = sum(1 for p in problemas if p.nivel == "erro")
    print(f"{erros} erro(s), {len(problemas) - erros} aviso(s)." if problemas else "Nenhum problema encontrado.")
    return 1 if erros else 0


def iniciar(nome: str | None) -> int:
    inv = _carregar()
    if inv is None:
        return 1
    pm = criar_pm2()
    procs = _processos(pm)
    if procs is None:
        return 2
    problemas = inventario.validar(inv)
    barrados = inventario.bloqueados(problemas)
    esperados = inventario.nomes_esperados(inv)
    if nome:
        if nome not in esperados:
            print(f"{nome} não está ativo no inventário ({caminhos.arquivo_inventario().name}).")
            return 1
        if nome in procs:
            print(f"{nome} já está no PM2 (estado: {procs[nome].get('status')}). Nada foi feito.\n"
                  f"Para religar: supervisor reiniciar {nome}")
            return 0
        alvos = [nome]
    else:
        alvos = [n for n in esperados if n not in procs]
        if not alvos:
            print("Nada a iniciar: todos os serviços ativos já estão no PM2 (nenhum foi religado).")
            return 0
    for n in [a for a in alvos if a in barrados]:
        print(f"{n}: não iniciado, há erro no inventário:")
        for p in problemas:
            if p.nivel == "erro" and f"({n})" in p.onde:
                print(f"  {p}")
    alvos = [a for a in alvos if a not in barrados]
    if not alvos:
        return 1
    ok, detalhe = pm.iniciar(alvos)
    pm.salvar()
    print(f"iniciados: {', '.join(alvos)}" if ok else f"FALHOU ao iniciar {', '.join(alvos)}: {detalhe}")
    return 0 if ok else 1


def adicionar(nome: str) -> int:
    inv = _carregar()
    if inv is None:
        return 1
    bloco = next((s for s in inv["servicos"] if isinstance(s, dict) and s.get("nome") == nome), None)
    if bloco is None:
        print(f"Não há bloco '{nome}' no inventário. Copie um bloco de exemplo, ajuste e rode de novo.")
        return 1
    if bloco.get("ativo", True) is False:
        print(f"'{nome}' está com \"ativo\": false. Revise o bot, mude para true e rode de novo.\n"
              "Atenção: com true, o guardião sobe o serviço sozinho em até 10 min mesmo sem este comando.")
        return 1
    do_servico = [p for p in inventario.validar(inv) if f"({nome})" in p.onde]
    for p in do_servico:
        print(f"  {p}")
    return iniciar(nome)


def remover(nome: str, forcar: bool) -> int:
    inv = _carregar()
    if inv and nome in inventario.nomes_esperados(inv) and not forcar:
        print(f"{nome} ainda está ativo no inventário: o guardião o subiria de novo em até 10 min.\n"
              "Ponha \"ativo\": false (ou apague o bloco) antes, ou use --forcar.")
        return 1
    pm = criar_pm2()
    ok, detalhe = pm.remover(nome)
    pm.salvar()
    print(f"{nome} removido do PM2." if ok else f"FALHOU: {detalhe}")
    return 0 if ok else 1


def recarregar(confirmar: bool) -> int:
    if not confirmar:
        print("'recarregar' reaplica o inventário INTEIRO e, na prática, RELIGA todos os serviços que já rodam.\n"
              "Para só adicionar um serviço use 'supervisor adicionar <nome>'. Se é isso mesmo (mudou um bloco\n"
              "existente ou removeu um serviço), rode: supervisor recarregar --confirmar")
        return 1
    inv = _carregar()
    if inv is None:
        return 1
    if inventario.tem_erro(inventario.validar(inv)):
        print("O inventário tem erros; corrija antes (supervisor validar).")
        return 1
    pm = criar_pm2()
    pm.interativo("startOrReload", str(caminhos.ecosystem()), "--update-env")
    procs = _processos(pm)
    if procs is None:
        return 2
    manter = set(inventario.nomes_esperados(inv))
    for nome in procs:
        if nome not in manter and not nome.startswith(caminhos.PREFIXO_MODULO_PM2):
            print(f"removendo do PM2 (saiu do inventário): {nome}")
            pm.remover(nome)
    pm.salvar()
    return 0


def testar_alerta() -> int:
    inv = _carregar()
    if inv is None:
        return 1
    so = {"log", "arquivo"} if caminhos.pasta_demo() else None
    desp = Despachante.do_inventario(inv, so_tipos=so)
    texto = f"Teste de alerta do service-supervisor ({dt.datetime.now():%d/%m %H:%M}). Se chegou, o canal funciona."
    msg = Mensagem("[supervisor] teste de alerta", texto, "info", caminhos.NOME_VIGIA, "teste")
    algum = False
    for c in desp.canais:
        pronto, motivo = c.configurado()
        if not pronto:
            print(f"{c.nome} ({c.tipo}): não configurado - {motivo}")
            continue
        try:
            c.enviar(msg)
            print(f"{c.nome} ({c.tipo}): ok")
            desp._registrar(msg, c, True, None)
            algum = True
        except Exception as e:  # noqa: BLE001
            print(f"{c.nome} ({c.tipo}): FALHOU - {type(e).__name__}: {e}")
            desp._registrar(msg, c, False, f"{type(e).__name__}: {e}")
    for i in desp.inativos:
        print(f"{i['nome']} ({i['tipo']}): {i['motivo']}")
    for a in desp.avisos:
        print(f"aviso: {a}")
    return 0 if algum else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    acao = argv[0] if argv else "status"
    alvo = argv[1] if len(argv) > 1 and not argv[1].startswith("--") else None
    if acao == "status":
        return status()
    if acao == "validar":
        return validar()
    if acao == "iniciar":
        return iniciar(alvo)
    if acao == "adicionar" and alvo:
        return adicionar(alvo)
    if acao == "remover" and alvo:
        return remover(alvo, "--forcar" in argv)
    if acao == "recarregar":
        return recarregar("--confirmar" in argv)
    if acao == "testar-alerta":
        return testar_alerta()
    if acao == "guardiao":
        for nota in guardiao.executar(criar_pm2()):
            print(nota)
        return 0
    if acao == "vigia":
        return vigia.main(argv[1:])
    pm = criar_pm2()
    if acao == "logs" and alvo:
        return pm.interativo("logs", alvo, "--lines", argv[2] if len(argv) > 2 else "80", "--nostream")
    if acao == "reiniciar" and alvo:
        ok, detalhe = pm.reiniciar(alvo)
        print(f"{alvo} religado." if ok else f"FALHOU: {detalhe}")
        return 0 if ok else 1
    if acao == "parar" and alvo:
        ok, detalhe = pm.parar(alvo)
        pm.salvar()
        print(f"{alvo} parado (o guardião não religa serviço parado; para voltar: supervisor reiniciar {alvo})."
              if ok else f"FALHOU: {detalhe}")
        return 0 if ok else 1
    if acao == "monitor":
        return pm.interativo("monit")
    print(__doc__)
    return 0 if acao in ("ajuda", "help", "-h", "--help") else 1
