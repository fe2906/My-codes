"""
Monta o JSON que a página lê (/api/status) a partir da última foto de cada coleta.

Regras que não podem quebrar:
  - dado velho nunca parece atual: seção atrasada ou com erro entra na lista de problemas (o PM2 como crítico);
  - sem leitura recente do PM2, nenhum serviço é dado como "ok" (fica "desconhecido");
  - número faltante é None (a página mostra n/d), nunca 0;
  - logo depois de ligar, o painel diz "Carregando os dados…" em vez de "Tudo funcionando".
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import socket
import time
from collections import Counter

from .. import caminhos
from ..regras import GRAVIDADE, nivel_servico, pior
from ..util import iso
from . import uso_api
from .contexto import CARENCIA_SEG, Contexto
from .tarefas import calcular_tarefas

log = logging.getLogger("painel")
NOMES_SECAO = {"pm2": "PM2", "local": "Batimentos e vigia", "infra": "Testes de infraestrutura",
               "windows": "Agendador do Windows", "arquivos": "Arquivos compartilhados", "uso": "Consumo de API"}
ORIGENS_FIXAS = {"vigia": "Vigia (alertas)", "teste": "Teste de alerta"}


def cfg_servico(ctx: Contexto, nome: str) -> dict:
    c = (ctx.cfg.get("servicos") or {}).get(nome)
    return c if isinstance(c, dict) else {}


def pm2_fresco(ctx: Contexto, quando: dict) -> bool:
    q = quando.get("pm2")
    return q is not None and time.time() - q < ctx.estado.limite_atraso("pm2")


def lista_servicos(arquivos: dict, procs: dict) -> list[dict]:
    """Inventário (só os ativos) + o vigia + o que está no PM2 sem estar no inventário."""
    inv = ((arquivos or {}).get("inventario") or {}).get("servicos")
    lista = [s for s in inv if s.get("ativo", True) is not False] if inv else [
        {"nome": n, "batimento": {"tipo": "cliente"}} for n in procs
        if n != caminhos.NOME_VIGIA and not str(n).startswith(caminhos.PREFIXO_MODULO_PM2)]
    nomes = {s["nome"] for s in lista}
    if caminhos.NOME_VIGIA not in nomes:
        lista.append({"nome": caminhos.NOME_VIGIA, "descricao": "Vigia do supervisor", "modulo": "supervisor_servicos vigia",
                      "batimento": {"tipo": "cliente", "max_min": 5, "tolerancia_inicio_min": 5}})
        nomes.add(caminhos.NOME_VIGIA)
    for n in procs:
        if n not in nomes and not str(n).startswith(caminhos.PREFIXO_MODULO_PM2):
            lista.append({"nome": n, "descricao": "Está no PM2 mas não ativo no inventário", "batimento": {"tipo": "nenhum"}})
    return lista


def _entregues(entregas: list[dict]) -> dict[str, dict]:
    """id da mensagem -> primeira tentativa bem-sucedida (uma mensagem vai a vários canais)."""
    out: dict[str, dict] = {}
    for e in entregas:
        if e.get("ok") and e.get("id") and e["id"] not in out:
            out[e["id"]] = e
    return out


def calcular_servicos(ctx: Contexto, dados: dict, quando: dict, agora_dt: dt.datetime,
                      com_historico: bool = True) -> list[dict]:
    agora = agora_dt.timestamp()
    hoje = agora_dt.date().isoformat()
    procs = dados.get("pm2") or {}
    pm2_ok = pm2_fresco(ctx, quando)
    local = dados.get("local") or {}
    arquivos = dados.get("arquivos") or {}
    bats = local.get("batimentos") or {}
    vigia = local.get("vigia") or {}
    estados = arquivos.get("estados") or {}
    reinicios_vigia = vigia.get("reinicios") or {}
    entregues = list(_entregues(local.get("entregas") or []).values())
    out = []
    for s in lista_servicos(arquivos, procs):
        nome = s["nome"]
        p, bat, c = procs.get(nome), bats.get(nome), cfg_servico(ctx, nome)
        nivel, texto = nivel_servico(s, p, bat, agora, pm2_ok)
        reinicios = [t for t in reinicios_vigia.get(nome, []) if agora - t < 86400]
        conta = nome in reinicios_vigia or nome in (vigia.get("linhas") or {})
        info = (bat or {}).get("info") or {}
        meus = [e for e in entregues if e.get("origem") == nome]
        ultimo_envio = (estados.get(nome) or {}).get("ultimo_envio") or (max((e["quando"] for e in meus), default=None)) \
            or info.get("ultimo_envio")
        if s.get("modulo"):
            onde = f"python -m {s['modulo']}"
        elif s.get("pasta"):
            onde = os.path.join(s.get("pasta") or "", s.get("script") or "")
        else:
            onde = None
        item = {
            "nome": nome, "titulo": c.get("titulo") or nome, "resumo": c.get("resumo") or s.get("descricao") or "",
            "agenda": c.get("agenda") or "", "nivel": nivel, "texto": texto,
            "pm2": (p or {}).get("status") or ("ausente" if pm2_ok else "sem leitura"),
            "ativo_desde": iso(p["inicio_ms"] / 1000) if p and p.get("inicio_ms") and p.get("status") == "online" else None,
            "reinicios_24h": len(reinicios) if conta else None,
            "memoria_mb": (p or {}).get("memoria_mb"), "cpu": (p or {}).get("cpu"),
            "batimento": {"quando": iso(bat["ts"]), "idade_s": round(agora - bat["ts"]), "estado": bat.get("estado"),
                          "info": info} if bat else None,
            "max_min": float((s.get("batimento") or {}).get("max_min", 5)),
            "onde": onde,
            "ultimo_envio": ultimo_envio,
            "ultima_execucao": (estados.get(nome) or {}).get("ultima_execucao") or info.get("ultima_execucao"),
            "depende_de": [d for d in c.get("depende_de") or [] if isinstance(d, str)],
            "envia_mensagens": bool(c.get("envia_mensagens")) or bool(meus),
            "mensagens_hoje": sum(1 for e in meus if str(e.get("quando", "")).startswith(hoje)),
        }
        if com_historico:
            item["historico"] = ctx.hist.faixa(nome, agora_dt, reinicios)
        out.append(item)
    return out


def calcular_canais(dados: dict, agora_dt: dt.datetime) -> list[dict]:
    """Um item por canal de alerta: o vigia diz quais existem; as entregas dizem como foram."""
    local = dados.get("local") or {}
    canais = (local.get("vigia") or {}).get("canais") or []
    entregas = local.get("entregas") or []
    hoje = agora_dt.date().isoformat()
    out = []
    for c in canais:
        nome = c.get("nome")
        minhas = [e for e in entregas if e.get("canal") == nome]
        oks = [e for e in minhas if e.get("ok")]
        ultima = max(minhas, key=lambda e: str(e.get("quando")), default=None)
        if not c.get("ativo", True):
            nivel, texto = "parado", c.get("motivo") or "desativado"
        elif not c.get("configurado", True):
            nivel, texto = "aviso", c.get("motivo") or "não configurado"
        elif ultima and not ultima.get("ok"):
            nivel, texto = "grave", f"última entrega falhou: {str(ultima.get('erro') or '')[:120]}"
        elif oks:
            nivel, texto = "ok", "entregando"
        else:
            nivel, texto = "info", "pronto, sem envio ainda"
        out.append({"nome": nome, "tipo": c.get("tipo"), "nivel": nivel, "texto": texto,
                    "depende_de": c.get("depende_de"), "nivel_minimo": c.get("nivel_minimo") or "info",
                    "ultimo_ok": max((e["quando"] for e in oks), default=None),
                    "ultima_falha": max((e["quando"] for e in minhas if not e.get("ok")), default=None),
                    "enviados_hoje": sum(1 for e in oks if str(e.get("quando", "")).startswith(hoje))})
    return out


def calcular_infra(ctx: Contexto, dados: dict, erros: dict, secoes: dict) -> list[dict]:
    out = []
    infra_velha = secoes["infra"]["atrasado"]
    for c in dados.get("infra") or []:
        if infra_velha:
            out.append({"id": c["id"], "titulo": c["titulo"], "nivel": "desconhecido", "texto": "sem leitura recente"})
        elif c.get("ok"):
            out.append({"id": c["id"], "titulo": c["titulo"], "nivel": "ok",
                        "texto": f"respondeu em {c.get('ms')} ms" if c.get("ms") is not None else "ok"})
        else:
            motivo = f"sem resposta há {c['travado_s']} s" if c.get("travado_s") is not None else "sem resposta"
            out.append({"id": c["id"], "titulo": c["titulo"], "nivel": c.get("nivel_falha") or "critico",
                        "texto": motivo, "detalhe": c.get("falha") or c.get("erro")})
    if "pm2" in erros:
        out.append({"id": "pm2", "titulo": "PM2", "nivel": "critico", "texto": "não responde", "detalhe": erros["pm2"][1]})
    elif secoes["pm2"]["atrasado"]:
        out.append({"id": "pm2", "titulo": "PM2", "nivel": "desconhecido", "texto": "sem leitura recente"})
    else:
        n = len([p for p in (dados.get("pm2") or {}) if not str(p).startswith(caminhos.PREFIXO_MODULO_PM2)])
        out.append({"id": "pm2", "titulo": "PM2" + (" (simulado)" if ctx.demo else ""), "nivel": "ok",
                    "texto": f"{n} processos"})
    vpn_cfg = ctx.cfg.get("vpn") if isinstance(ctx.cfg.get("vpn"), dict) else None
    win = dados.get("windows")
    if vpn_cfg and win is not None:
        titulo = vpn_cfg.get("titulo") or "VPN"
        if win.get("vpn") is None or secoes["windows"]["atrasado"]:
            out.append({"id": "vpn", "titulo": titulo, "nivel": "desconhecido", "texto": "sem leitura",
                        "detalhe": win.get("erro_vpn")})
        elif any(str(a.get("status")).lower() == "up" for a in win["vpn"]):
            out.append({"id": "vpn", "titulo": titulo, "nivel": "aviso", "texto": "LIGADA", "detalhe": vpn_cfg.get("detalhe")})
        else:
            out.append({"id": "vpn", "titulo": titulo, "nivel": "ok", "texto": "desligada" if win["vpn"] else "não instalada"})
    return out


def _origem(ctx: Contexto, origem: str | None) -> str:
    return ORIGENS_FIXAS.get(str(origem)) or cfg_servico(ctx, str(origem)).get("titulo") or str(origem or "?")


def calcular_eventos(ctx: Contexto, dados: dict, tarefas: list[dict], horas: int = 48) -> list[dict]:
    limite = iso(dt.datetime.now() - dt.timedelta(hours=horas))
    local = dados.get("local") or {}
    ev = list(local.get("eventos") or [])
    for e in _entregues(local.get("entregas") or []).values():
        if e.get("origem") not in ("vigia", None):         # os alertas do vigia já entram pelo log dele
            nivel = e.get("nivel") if e.get("nivel") in ("aviso", "grave", "critico") and not e.get("resolvido") else "info"
            ev.append({"quando": e["quando"], "nivel": nivel, "origem": "Entrega",
                       "texto": f"Mensagem entregue · {_origem(ctx, e.get('origem'))}: {str(e.get('assunto') or '')[:120]}"})
    for e in local.get("entregas") or []:
        if e.get("ok") is False:
            ev.append({"quando": e["quando"], "nivel": "aviso", "origem": "Entrega",
                       "texto": f"Canal {e.get('canal')} falhou: {str(e.get('erro') or '')[:120]}"})
    for t in tarefas:
        if t.get("repete_min") and t["nivel"] == "ok":    # o guardião (a cada 10 min) só entra se der problema
            continue
        if t.get("ultima"):
            ev.append({"quando": t["ultima"], "nivel": t["nivel"] if t["nivel"] != "parado" else "info",
                       "origem": "Agendador", "texto": f"Tarefa {t['nome']}: {t['resultado']}"})
    ev = [e for e in ev if e.get("quando") and str(e["quando"]) >= limite]
    ev.sort(key=lambda e: str(e["quando"]), reverse=True)
    return ev[:60]


def calcular_secoes(ctx: Contexto, quando: dict, erros: dict) -> dict:
    agora = time.time()
    secoes = {}
    for s in NOMES_SECAO:
        q = quando.get(s)
        secoes[s] = {"atualizado": iso(q), "erro": erros[s][1] if s in erros else None,
                     "erro_desde": iso(erros[s][0]) if s in erros else None,
                     "atrasado": q is None or agora - q > ctx.estado.limite_atraso(s),
                     "carregando": q is None and s not in erros and agora - ctx.estado.inicio < CARENCIA_SEG}
    return secoes


def calcular_uso(ctx: Contexto, dados: dict, agora_dt: dt.datetime) -> dict:
    """Seção secundária: se falhar, vira aviso nela mesma, nunca 500 (o batimento do painel depende do status)."""
    try:
        titulos = {n: c.get("titulo") for n, c in (ctx.cfg.get("servicos") or {}).items()
                   if isinstance(c, dict) and c.get("titulo")}
        return uso_api.resumo(dados.get("uso"), agora_dt.date(), ctx.cfg.get("uso_api") or {}, titulos)
    except Exception as e:  # noqa: BLE001
        log.warning("resumo do consumo de API falhou: %s: %s", type(e).__name__, e)
        return {"disponivel": False, "erro": f"não consegui montar o resumo ({type(e).__name__}: {str(e)[:160]})"}


def montar(ctx: Contexto) -> dict:
    agora_dt = dt.datetime.now()
    dados, quando, erros = ctx.estado.foto()
    secoes = calcular_secoes(ctx, quando, erros)
    local = dados.get("local") or {}
    arquivos = dados.get("arquivos") or {}
    servicos = calcular_servicos(ctx, dados, quando, agora_dt)
    tarefas = calcular_tarefas(dados.get("windows"), {k: v for k, v in (ctx.cfg.get("tarefas") or {}).items()
                                                      if isinstance(v, dict)}, agora_dt)
    infra = calcular_infra(ctx, dados, erros, secoes)
    canais = calcular_canais(dados, agora_dt)
    vigia = local.get("vigia") or {}
    incidentes = vigia.get("incidentes") or []

    problemas = []
    com_problema = set()
    for s in servicos:
        if GRAVIDADE.get(s["nivel"], 0) >= 2:
            problemas.append({"nivel": s["nivel"], "texto": f"{s['titulo']}: {s['texto']}"})
            com_problema.add(s["nome"])
    for i in infra:
        if GRAVIDADE.get(i["nivel"], 0) >= 2:
            problemas.append({"nivel": i["nivel"], "texto": f"{i['titulo']}: {i['texto']}"})
    for t in tarefas:
        if GRAVIDADE.get(t["nivel"], 0) >= 2:
            problemas.append({"nivel": t["nivel"], "texto": f"Tarefa {t['nome']}: {t['resultado']}", "quando": t.get("ultima")})
    for c in canais:
        if GRAVIDADE.get(c["nivel"], 0) >= 2:
            problemas.append({"nivel": c["nivel"], "texto": f"Canal de alerta {c['nome']}: {c['texto']}",
                              "quando": c.get("ultima_falha")})
    for inc in incidentes:
        if inc.get("servico") not in com_problema:
            nivel = inc.get("nivel") if inc.get("nivel") in GRAVIDADE else "grave"
            desde = inc.get("desde")
            problemas.append({"nivel": nivel, "texto": "Vigia: " + " ".join(str(inc.get("texto") or "").split()),
                              "quando": iso(desde) if isinstance(desde, (int, float)) else None})
    for s, info in secoes.items():                       # dado velho nunca passa por atual
        if info["carregando"] or (info["erro"] is None and not info["atrasado"]):
            continue
        if s == "pm2" and info["erro"]:
            continue                                     # já entrou pelo chip "PM2: não responde"
        nivel = "critico" if s == "pm2" else "aviso"
        ultima = f" (última leitura boa: {info['atualizado'][11:16]})" if info["atualizado"] else ""
        txt = f"{NOMES_SECAO[s]}: " + ("não consegui atualizar agora" if info["erro"] else "sem leitura recente") + ultima
        problemas.append({"nivel": nivel, "texto": txt})
    for nome, msg in (arquivos.get("erros") or {}).items():
        if "arquivos" not in erros:
            problemas.append({"nivel": "aviso", "texto": f"Arquivos compartilhados: a leitura de '{nome}' falhou ({str(msg)[:100]})"})
    problemas.sort(key=lambda p: -GRAVIDADE.get(p["nivel"], 0))
    nivel_geral = pior(p["nivel"] for p in problemas)
    n = len(problemas)
    carregando = any(i["carregando"] for i in secoes.values())
    if not n and carregando:
        titulo, nivel_geral = "Carregando os dados…", "desconhecido"
    elif not n:
        titulo = "Tudo funcionando"
    elif nivel_geral == "aviso":
        titulo = "1 ponto de atenção" if n == 1 else f"{n} pontos de atenção"
    else:
        titulo = "1 problema" if n == 1 else f"{n} problemas"

    hoje = agora_dt.date().isoformat()
    tem_local = "local" in dados
    entregues_hoje = [e for e in _entregues(local.get("entregas") or []).values() if str(e["quando"]).startswith(hoje)]
    por_origem = Counter(_origem(ctx, e.get("origem")) for e in entregues_hoje)
    no_ar = [s for s in servicos if s["pm2"] == "online" and s["nivel"] in ("ok", "aviso")]
    rein = {s["titulo"]: s["reinicios_24h"] for s in servicos if s.get("reinicios_24h")}
    tem_rein = any(s.get("reinicios_24h") is not None for s in servicos)
    proxima = min((t for t in tarefas if t.get("proxima") and t["nivel"] != "parado"), key=lambda t: t["proxima"], default=None)
    return {
        "agora": iso(agora_dt), "maquina": socket.gethostname(), "porta": ctx.porta, "demo": ctx.demo is not None,
        "titulo": ctx.cfg.get("titulo") or "Painel dos Serviços", "subtitulo": ctx.cfg.get("subtitulo") or "service-supervisor",
        "geral": {"nivel": nivel_geral, "titulo": titulo, "problemas": problemas[:12], "carregando": carregando},
        "numeros": {
            "bots_no_ar": len(no_ar) if pm2_fresco(ctx, quando) else None, "bots_total": len(servicos),
            "incidentes": len(incidentes) if vigia else None,
            "mensagens_hoje": len(entregues_hoje) if tem_local else None, "mensagens_por_origem": dict(por_origem),
            "reinicios_24h": sum(rein.values()) if tem_rein else None, "reinicios_por_servico": rein,
            "tarefas_total": len(tarefas) if dados.get("windows") is not None else None,
            "tarefas_ok": sum(1 for t in tarefas if t["nivel"] in ("ok", "parado")),
            "proxima_tarefa": {"nome": proxima["nome"], "quando": proxima["proxima"]} if proxima else None,
        },
        "servicos": servicos,
        "infra": infra,
        "canais": canais,
        "tarefas": tarefas,
        "uso": calcular_uso(ctx, dados, agora_dt),
        "eventos": calcular_eventos(ctx, dados, tarefas),
        "vigia": {"atualizado": vigia.get("atualizado"), "ultimo_resumo": vigia.get("ultimo_resumo"),
                  "nome": caminhos.NOME_VIGIA},
        "secoes": secoes,
        "historico_desde": ctx.hist.desde(),
        "tarefas_pasta": ctx.cfg.get("tarefas_pasta") or "\\",
    }
