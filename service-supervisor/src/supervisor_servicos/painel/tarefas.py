"""
Tarefas do Agendador do Windows (uma pasta, configurada no painel.json): coleta por PowerShell e regras de estado.

Nunca coleta a AÇÃO (o comando) das tarefas: ela pode conter caminhos e argumentos sensíveis.
"""
from __future__ import annotations

import datetime as dt
import re

from ..regras import fmt_dur, pior

PS_WINDOWS = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$erro = $null; $t = @()
try {
  $lista = @(Get-ScheduledTask -TaskPath '__PASTA__' -ErrorAction Stop)
  $t = @($lista | ForEach-Object {
    $tarefa = $_
    $i = $null; try { $i = $tarefa | Get-ScheduledTaskInfo -ErrorAction Stop } catch { $i = $null }
    $ult = $null; if ($i -and $i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { $ult = $i.LastRunTime.ToString('s') }
    $prox = $null; if ($i -and $i.NextRunTime -and $i.NextRunTime.Year -gt 2000) { $prox = $i.NextRunTime.ToString('s') }
    $res = $null; if ($i) { $res = [int64]$i.LastTaskResult }
    [pscustomobject]@{
      nome = $tarefa.TaskName; estado = [string]$tarefa.State; ultima = $ult; resultado = $res; proxima = $prox
      gatilhos = @($tarefa.Triggers | ForEach-Object { $g = $_; [pscustomobject]@{ tipo = $g.CimClass.CimClassName; inicio = $g.StartBoundary;
        dias_semana = $g.DaysOfWeek; intervalo_dias = $g.DaysInterval; repetir = $g.Repetition.Interval; habilitado = $g.Enabled } })
    }
  })
} catch {
  if ([string]$_.CategoryInfo.Category -ne 'ObjectNotFound') { $erro = 'Get-ScheduledTask: ' + $_.Exception.Message }
}
$v = $null; $erro_vpn = $null
if ('__VPN__' -ne '') {
  try {
    $v = @(Get-NetAdapter -IncludeHidden -ErrorAction Stop | Where-Object { $_.InterfaceDescription -match '__VPN__' -or $_.Name -match '__VPN__' } |
      ForEach-Object { [pscustomobject]@{ nome = $_.Name; descricao = $_.InterfaceDescription; status = [string]$_.Status } })
  } catch { $erro_vpn = 'Get-NetAdapter: ' + $_.Exception.Message }
}
ConvertTo-Json -InputObject ([pscustomobject]@{ tarefas = $t; vpn = $v; erro = $erro; erro_vpn = $erro_vpn }) -Depth 6 -Compress
"""

DIAS_SEMANA = ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"]     # bit 0 = domingo
CODIGOS = {
    0: ("ok", "ok"),
    267008: ("ok", "pronta"),
    267009: ("ok", "rodando agora"),
    267010: ("parado", "desativada"),
    267011: ("desconhecido", "ainda não rodou"),
    267012: ("aviso", "sem mais execuções agendadas"),
    267013: ("aviso", "não está agendada"),
    267014: ("aviso", "interrompida pelo usuário"),
    267015: ("aviso", "sem gatilho válido"),
    267016: ("ok", "dispara por evento"),
    2147750687: ("aviso", "já estava rodando"),
    2147946720: ("aviso", "recusada pelo Windows (ninguém logado?)"),
    2147942402: ("grave", "arquivo não encontrado"),
    2147942403: ("grave", "caminho não encontrado (drive de rede fora?)"),
    3221225786: ("aviso", "encerrada (Ctrl+C ou desligamento)"),
}
SEM_HORARIO = {"Logon", "Boot", "Event", "Registration", "SessionStateChange", "Idle"}   # gatilhos sem "próxima"


def montar_script(pasta: str, padrao_vpn: str | None) -> str:
    pasta = str(pasta or "\\").replace("'", "''")
    vpn = str(padrao_vpn or "").replace("'", "''")
    return PS_WINDOWS.replace("__PASTA__", pasta).replace("__VPN__", vpn)


def lista(v) -> list:
    return v if isinstance(v, list) else ([v] if v else [])     # o PowerShell 5.1 desfaz lista de 1 item


def dur_iso(txt) -> int | None:
    """'PT10M' -> 10 (minutos)."""
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(txt or ""))
    if not m or not any(m.groups()):
        return None
    d, h, mi, _ = (int(x or 0) for x in m.groups())
    return d * 1440 + h * 60 + mi or None


def _fmt_min(m: int) -> str:
    return f"{m} min" if m < 60 else (f"{m // 60} h" if m % 60 == 0 else f"{m // 60}h{m % 60:02d}")


def data(txt) -> dt.datetime | None:
    if not txt:
        return None
    try:
        return dt.datetime.fromisoformat(str(txt)[:19])
    except ValueError:
        try:
            return dt.datetime.combine(dt.date.fromisoformat(str(txt)[:10]), dt.time())
        except ValueError:
            return None


def agenda_tarefa(gatilhos: list[dict]) -> tuple[str, int | None, set[str]]:
    partes, repete, tipos = [], None, set()
    for g in gatilhos:
        if g.get("habilitado") is False:
            continue
        tipo = str(g.get("tipo") or "").replace("MSFT_Task", "").replace("Trigger", "")
        tipos.add(tipo)
        hora = str(g.get("inicio") or "")[11:16]
        rep = dur_iso(g.get("repetir"))
        repete = rep or repete
        if tipo == "Daily":
            n = int(g.get("intervalo_dias") or 1)
            txt = f"todo dia {hora}" if n == 1 else f"a cada {n} dias {hora}"
        elif tipo == "Weekly":
            mask = int(g.get("dias_semana") or 0)
            dias = [i for i in range(7) if mask & (1 << i)]
            txt = (f"dias úteis {hora}" if dias == [1, 2, 3, 4, 5] else f"todo dia {hora}" if len(dias) == 7
                   else ", ".join(DIAS_SEMANA[i] for i in dias) + f" {hora}")
        elif tipo == "Time":
            txt = f"a cada {_fmt_min(rep)}" if rep else f"uma vez {hora}"
        elif tipo == "Logon":
            txt = "ao entrar no Windows"
        elif tipo == "Boot":
            txt = "ao ligar o PC"
        else:
            txt = tipo.lower() or "?"
        if rep and tipo != "Time":
            txt += f" (repete a cada {_fmt_min(rep)})"
        partes.append(txt)
    return (" · ".join(partes) or "sem gatilho ativo"), repete, tipos


def calcular_tarefas(win: dict | None, cfg_tarefas: dict, agora_dt: dt.datetime) -> list[dict]:
    """Nível de cada tarefa. Toda tarefa listada no painel.json é ESPERADA: se sumir do Agendador, vira grave."""
    out = []
    for t in (win or {}).get("tarefas") or []:
        agenda, repete, tipos = agenda_tarefa(t.get("gatilhos") or [])
        estado = str(t.get("estado"))
        codigo = t.get("resultado")
        if estado == "Disabled":
            nivel, txt = "parado", "desativada"
        elif estado == "Running":
            nivel, txt = "ok", "rodando agora"
        elif not t.get("ultima") or codigo is None:
            nivel, txt = "desconhecido", "ainda não rodou" if not t.get("ultima") else "sem informação da última execução"
        else:
            codigo = int(codigo)
            nivel, txt = CODIGOS.get(codigo, ("grave", f"falhou (código {codigo if codigo < 65536 else hex(codigo)})"))
        ultima, proxima = data(t.get("ultima")), data(t.get("proxima"))
        if nivel != "parado" and estado != "Running":
            if not tipos:                     # sem gatilho: só manual. Se a última rodou bem, não é problema
                if nivel == "ok":
                    txt += " · sem gatilho (só manual)"
                else:
                    nivel, txt = pior([nivel, "aviso"]), txt + " · sem gatilho ativo"
            elif repete and ultima:
                # só cobra a repetição dentro da janela ativa (a próxima está perto ou já passou): uma repetição
                # limitada ao horário comercial não vira "atrasada" fora da janela
                sem_rodar = (agora_dt - ultima).total_seconds()
                janela_ativa = proxima is not None and (proxima - agora_dt).total_seconds() <= (repete + 1) * 60
                if sem_rodar > (2 * repete + 5) * 60 and janela_ativa:
                    nivel, txt = "grave", f"atrasada: não roda há {fmt_dur(sem_rodar)}"
            if not t.get("proxima") and not (tipos <= SEM_HORARIO):
                nivel, txt = pior([nivel, "aviso"]), txt + " · sem próxima execução marcada"
        out.append({"nome": t.get("nome"), "resumo": (cfg_tarefas.get(t.get("nome")) or {}).get("resumo") or "",
                    "agenda": agenda, "estado": estado, "ultima": t.get("ultima"), "codigo": codigo,
                    "resultado": txt, "nivel": nivel, "proxima": t.get("proxima"), "repete_min": repete})
    if win is not None:
        presentes = {t["nome"] for t in out}
        for nome, c in cfg_tarefas.items():
            if nome not in presentes and not nome.startswith("_"):
                out.append({"nome": nome, "resumo": (c or {}).get("resumo") or "", "agenda": "—", "estado": "Ausente",
                            "ultima": None, "codigo": None, "resultado": "não está no Agendador do Windows",
                            "nivel": "grave", "proxima": None, "repete_min": None})
    return out
