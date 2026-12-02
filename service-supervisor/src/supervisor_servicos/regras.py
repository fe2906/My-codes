"""
Regras puras (sem disco, sem PM2, sem relógio implícito): idade do batimento, nível de cada serviço e as
transições de incidente que o vigia aplica. Tudo aqui é testado em tests/test_regras.py.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

GRAVIDADE = {"ok": 0, "parado": 0, "info": 0, "desconhecido": 1, "aviso": 2, "grave": 3, "critico": 4}
ESTADOS_BATIMENTO = {
    "ok": "No ar",
    "processando": "Trabalhando agora",
    "iniciando": "Iniciando",
    "aguardando_acao": "Precisa de uma pessoa",
    "degradado": "Com falhas (tentando de novo)",
}
TIPOS_BATIMENTO = ("cliente", "arquivo", "nenhum")
INCIDENTES_DE_BATIMENTO = ("sem_batimento", "acao", "travado")
_RE_HORA = re.compile(r"^(\d{1,2}):(\d{2})$")


def pior(niveis) -> str:
    niveis = list(niveis)
    return max(niveis, key=lambda n: GRAVIDADE.get(n, 0)) if niveis else "ok"


def fmt_dur(seg: float | None) -> str:
    if seg is None:
        return "n/d"
    seg = max(0.0, seg)
    if seg < 60:
        return f"{seg:.0f} s"
    if seg < 3600:
        return f"{seg / 60:.0f} min"
    if seg < 86400:
        return f"{seg / 3600:.1f} h".replace(".", ",")
    return f"{seg / 86400:.1f} d".replace(".", ",")


def hora_do_dia(texto) -> dt.time | None:
    """'08:30' ou '8:30' -> time(8, 30). Inválido -> None.

    O original comparava textos ('08:31' < '8:30' é verdadeiro), então um horário sem o zero à esquerda fazia o
    resumo diário nunca sair, sem erro nenhum."""
    m = _RE_HORA.match(str(texto or "").strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return dt.time(h, mi) if h < 24 and mi < 60 else None


@dataclass(frozen=True)
class ParamBatimento:
    tipo: str
    max_min: float
    tolerancia_min: float


def parametros_batimento(s: dict) -> ParamBatimento:
    """Como o vigia cobra o batimento de um serviço. Sem 'tolerancia_inicio_min': o maior entre max_min e 5 min."""
    bat = s.get("batimento") or {"tipo": "nenhum"}
    max_min = float(bat.get("max_min", 5))
    return ParamBatimento(str(bat.get("tipo", "nenhum")), max_min, float(bat.get("tolerancia_inicio_min", max(max_min, 5))))


def uptime_seg(p: dict | None, agora: float) -> float | None:
    if not p or not p.get("inicio_ms"):
        return None
    return agora - float(p["inicio_ms"]) / 1000


def no_inicio(p: dict | None, param: ParamBatimento, agora: float) -> bool:
    """Ainda dentro da tolerância de partida: o bot pode demorar para mandar o primeiro batimento."""
    up = uptime_seg(p, agora)
    return up is not None and up < param.tolerancia_min * 60


def batimento_vencido(idade_seg: float | None, param: ParamBatimento) -> bool:
    return idade_seg is not None and idade_seg > param.max_min * 60


def nivel_servico(s: dict, p: dict | None, bat: dict | None, agora: float, pm2_ok: bool = True) -> tuple[str, str]:
    """Nível e texto curto de um serviço para o painel. `bat` = {'ts', 'estado'} ou None."""
    if not pm2_ok:                                      # sem leitura recente do PM2 não dá para afirmar nada
        return "desconhecido", "PM2 sem leitura recente"
    if p is None:
        return "critico", "Fora do PM2"
    status = p.get("status")
    if status == "stopped":
        return "parado", "Parado de propósito"
    if status == "errored":
        return "critico", "Com erro no PM2"
    if status in ("launching", "stopping"):
        return "aviso", "Religando (PM2)" if status == "launching" else "Parando (PM2)"
    if status != "online":
        return "grave", f"PM2: {status}"
    param = parametros_batimento(s)
    if param.tipo == "nenhum":
        return "ok", "No ar"
    inicio = no_inicio(p, param, agora)
    if not bat:
        return ("aviso", "Iniciando") if inicio else ("grave", "Sem batimento")
    idade = agora - float(bat.get("ts") or 0)
    if batimento_vencido(idade, param):
        return ("aviso", "Iniciando") if inicio else ("grave", f"Sem sinal há {fmt_dur(idade)}")
    estado = bat.get("estado") or "ok"
    if estado == "aguardando_acao":
        return "critico", ESTADOS_BATIMENTO[estado]
    if estado in ("degradado", "iniciando"):
        return "aviso", ESTADOS_BATIMENTO[estado]
    return "ok", ESTADOS_BATIMENTO.get(estado, "No ar")


# ---- transições de incidente (o que o vigia faz a cada ciclo, para cada serviço) --------------------
@dataclass
class Abrir:
    tipo: str
    nivel: str
    texto: str


@dataclass
class Decisao:
    abrir: list[Abrir] = field(default_factory=list)
    fechar: list[str] = field(default_factory=list)      # o problema sumiu: avisa "Resolvido"
    encerrar: list[str] = field(default_factory=list)    # deixou de fazer sentido (parado de propósito): fecha sem alarde
    religar: str | None = None                           # motivo para religar (o vigia aplica o limite de frequência)


def avaliar_servico(s: dict, p: dict | None, idade_bat: float | None, estado_bat: str | None, agora: float,
                    reinicios_ultima_hora: int, limite_instavel: int = 4) -> Decisao:
    """Decide, sem efeito colateral, o que o vigia deve fazer com um serviço neste ciclo.

    p = processo no PM2 (None = ausente); idade_bat = segundos desde o último batimento (None = nunca)."""
    nome = s["nome"]
    d = Decisao()
    if p is None:
        d.abrir.append(Abrir("ausente", "grave",
                             f"{nome} não está carregado no PM2 (para subir só ele: supervisor iniciar {nome})."))
        return d
    d.fechar.append("ausente")

    status = p.get("status")
    if status == "stopped":
        # parado de propósito: o que estava aberto perde o sentido. No original, esses incidentes ficavam abertos
        # para sempre (no status, no painel e no resumo diário) enquanto o serviço estivesse parado.
        d.encerrar.extend([*INCIDENTES_DE_BATIMENTO, "instavel"])
        return d

    if reinicios_ultima_hora >= limite_instavel:
        d.abrir.append(Abrir("instavel", "grave", f"{nome} reiniciou {reinicios_ultima_hora}x na última hora (instável)."))
    elif reinicios_ultima_hora == 0:
        d.fechar.append("instavel")

    if status == "errored":
        d.religar = "entrou em erro no PM2"
        return d
    if status != "online":                              # launching, stopping, waiting restart: espera o PM2
        return d

    param = parametros_batimento(s)
    up = uptime_seg(p, agora)
    passou_tolerancia = up is not None and up >= param.tolerancia_min * 60
    if param.tipo == "nenhum":
        # sem batimento, "online depois da tolerância" é o único sinal de recuperação. No original, o incidente
        # aberto por um 'errored' nunca fechava neste tipo de serviço.
        if passou_tolerancia:
            d.fechar.append("travado")
        return d
    if not passou_tolerancia:
        return d
    if idade_bat is None:
        d.abrir.append(Abrir("sem_batimento", "grave",
                             f"{nome} roda há {fmt_dur(up)} sem mandar batimento (o bot usa cliente.batimento()?)."))
    elif batimento_vencido(idade_bat, param):
        d.religar = f"parou de responder há {idade_bat / 60:.0f} min (travado)"
    elif estado_bat == "aguardando_acao":
        d.abrir.append(Abrir("acao", "critico", f"{nome} está esperando uma ação humana (login, token, confirmação)."))
        d.fechar.extend(["sem_batimento", "travado"])
    else:
        d.fechar.extend(INCIDENTES_DE_BATIMENTO)
    return d


def reinicios_novos(anterior: int | None, atual: int) -> int:
    """Quantos reinícios aconteceram desde a última leitura do contador do PM2 (zerado por 'pm2 reset' = 0)."""
    if anterior is None:
        return 0
    return max(0, int(atual) - int(anterior))
