"""Máquina de estados dos rompimentos de limite, com trilha de auditoria.

Estados de um rompimento ativo:

    pendente ──justificar──► justificado ──aprovar (N membros do comitê)──► aprovado
       ▲                         │  ▲                                          │
       │                         │  └──── justificar de novo (zera aprovações) │
       └──── vencido ◄───────────┴──── prazo de reenquadramento passou ◄───────┘
                 └──justificar──► justificado

    qualquer estado ──(o limite volta a ser respeitado)──► resolvido (vai para o histórico)

Regras:
- só quem está em `justificadores` justifica; só quem está em `comite` aprova;
- aprovar exige justificativa registrada (não dá para aprovar no escuro);
- quem justificou não aprova o próprio rompimento (segregação de funções);
- justificar de novo invalida as aprovações anteriores (o conteúdo aprovado mudou);
- se a data de reenquadramento passa com o limite ainda rompido, o rompimento volta
  a exigir justificativa (estado `vencido`).
Não há e-mail: as pendências do dia vão para um arquivo texto e para o log.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date
from pathlib import Path

from .config import AprovacaoCfg

log = logging.getLogger(__name__)

ATIVOS = ("pendente", "justificado", "aprovado", "vencido")
A_NOTIFICAR = ("pendente", "justificado", "vencido")


class ErroTransicao(ValueError):
    """Operação não permitida pelo estado atual ou pelas regras de alçada."""


def _id(fundo: str, metrica: str) -> str:
    return f"{fundo}__{metrica}"


def _evento(e: dict, quando: str, evento: str, por: str | None = None, detalhe: str = "") -> None:
    e.setdefault("eventos", []).append({"quando": quando, "evento": evento, "por": por, "detalhe": detalhe})


def estado_vazio() -> dict:
    return {"ativos": {}, "historico": []}


def carregar(caminho: str | Path) -> dict:
    caminho = Path(caminho)
    if not caminho.exists():
        return estado_vazio()
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def salvar(estado: dict, caminho: str | Path) -> None:
    """Grava em arquivo temporário e troca (não deixa JSON pela metade se o processo cair)."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(estado, f, indent=2, ensure_ascii=False)
    os.replace(tmp, caminho)


def atualizar(estado: dict, rompimentos_hoje: list[dict], hoje: date) -> dict:
    """Incorpora a avaliação do dia. Devolve um resumo {novos, resolvidos, vencidos, mantidos}."""
    h = hoje.isoformat()
    agora = {_id(r["fundo"], r["metrica"]): r for r in rompimentos_hoje}
    resumo = {"novos": [], "resolvidos": [], "vencidos": [], "mantidos": []}

    for k in list(estado["ativos"]):
        if k not in agora:
            e = estado["ativos"].pop(k)
            e["status"], e["resolvido_em"] = "resolvido", h
            _evento(e, h, "resolvido", detalhe="limite voltou a ser respeitado")
            estado["historico"].append(e)
            resumo["resolvidos"].append(k)

    for k, r in agora.items():
        e = estado["ativos"].get(k)
        if e is None:
            e = {"id": k, "fundo": r["fundo"], "metrica": r["metrica"], "descricao": r.get("descricao", ""),
                 "status": "pendente", "detectado_em": h, "justificativa": None, "justificado_por": None,
                 "data_reenquadramento": None, "aprovacoes": [], "notificacoes": 0, "ultima_notificacao": None}
            _evento(e, h, "detectado", detalhe=f"valor {r['valor']:.6g}")
            estado["ativos"][k] = e
            resumo["novos"].append(k)
        else:
            resumo["mantidos"].append(k)
        e.update({"valor": r["valor"], "limite_min": r.get("limite_min"), "limite_max": r.get("limite_max"),
                  "modo": r.get("modo"), "data_ref": r.get("data_ref", h)})
        prazo = e.get("data_reenquadramento")
        if e["status"] in ("justificado", "aprovado") and prazo and h > prazo:
            e["status"], e["aprovacoes"] = "vencido", []
            _evento(e, h, "vencido", detalhe=f"prazo de reenquadramento {prazo} passou com o limite rompido")
            resumo["vencidos"].append(k)
    return resumo


def justificar(estado: dict, id_: str, por: str, texto: str, data_reenquadramento: str,
               regras: AprovacaoCfg, hoje: date) -> dict:
    e = _ativo(estado, id_)
    if por not in regras.justificadores:
        raise ErroTransicao(f"'{por}' não pode justificar (justificadores: {regras.justificadores})")
    if e["status"] not in ("pendente", "justificado", "vencido"):
        raise ErroTransicao(f"{id_} está '{e['status']}': não aceita justificativa")
    if not texto.strip():
        raise ErroTransicao("justificativa vazia")
    try:
        prazo = date.fromisoformat(data_reenquadramento)
    except ValueError as exc:
        raise ErroTransicao(f"data de reenquadramento inválida: {data_reenquadramento!r} (use AAAA-MM-DD)") from exc
    if prazo.isoformat() < e.get("data_ref", hoje.isoformat()):
        raise ErroTransicao("a data de reenquadramento não pode ser anterior à data do rompimento")
    if e["aprovacoes"]:
        _evento(e, hoje.isoformat(), "aprovacoes_zeradas", detalhe="nova justificativa")
    e.update({"status": "justificado", "justificativa": texto.strip(), "justificado_por": por,
              "data_reenquadramento": prazo.isoformat(), "aprovacoes": []})
    _evento(e, hoje.isoformat(), "justificado", por, f"reenquadramento até {prazo.isoformat()}")
    return e


def aprovar(estado: dict, id_: str, por: str, regras: AprovacaoCfg, hoje: date) -> dict:
    e = _ativo(estado, id_)
    if por not in regras.comite:
        raise ErroTransicao(f"'{por}' não pertence ao comitê ({regras.comite})")
    if e["status"] != "justificado":
        raise ErroTransicao(f"{id_} está '{e['status']}': só se aprova um rompimento justificado")
    if por == e["justificado_por"]:
        raise ErroTransicao(f"'{por}' justificou este rompimento e não pode aprová-lo")
    if por in e["aprovacoes"]:
        raise ErroTransicao(f"'{por}' já aprovou {id_}")
    e["aprovacoes"].append(por)
    _evento(e, hoje.isoformat(), "aprovado_por", por, f"{len(e['aprovacoes'])}/{regras.aprovacoes_necessarias}")
    if len(e["aprovacoes"]) >= regras.aprovacoes_necessarias:
        e["status"] = "aprovado"
        _evento(e, hoje.isoformat(), "aprovado", detalhe="alçada completa")
    return e


def pendencias(estado: dict, hoje: date) -> list[dict]:
    """Rompimentos que precisam de ação e ainda não foram notificados hoje."""
    h = hoje.isoformat()
    return [e for e in estado["ativos"].values()
            if e["status"] in A_NOTIFICAR and e.get("ultima_notificacao") != h]


def registrar_notificacao(estado: dict, ids: list[str], hoje: date) -> None:
    for k in ids:
        e = estado["ativos"][k]
        e["notificacoes"] = e.get("notificacoes", 0) + 1
        e["ultima_notificacao"] = hoje.isoformat()


def texto_pendencias(itens: list[dict], regras: AprovacaoCfg, hoje: date, n_ativos: int = 0) -> str:
    """Conteúdo do arquivo de pendências (no lugar de um e-mail)."""
    if not itens:
        if n_ativos:
            return (f"{hoje.isoformat()}: {n_ativos} rompimento(s) ativo(s), todos já notificados hoje ou "
                    "aprovados; nada novo a avisar.\n")
        return f"{hoje.isoformat()}: nenhum rompimento aguardando ação.\n"
    linhas = [f"Rompimentos de limite aguardando ação em {hoje.isoformat()}", ""]
    for e in itens:
        faixa = f"[{_fmt(e.get('limite_min'))} ; {_fmt(e.get('limite_max'))}]"
        acao = {"pendente": f"justificativa ({', '.join(regras.justificadores)})",
                "vencido": "nova justificativa: prazo de reenquadramento vencido",
                "justificado": f"aprovação do comitê ({len(e['aprovacoes'])}/{regras.aprovacoes_necessarias})"}[e["status"]]
        linhas.append(f"- {e['id']}: {e.get('descricao', e['metrica'])} = {_fmt(e.get('valor'))} fora de {faixa} "
                      f"(modo {e.get('modo')}, desde {e['detectado_em']}, aviso nº {e.get('notificacoes', 0) + 1}) "
                      f"-> aguardando {acao}")
    return "\n".join(linhas) + "\n"


def _fmt(v) -> str:
    return "-" if v is None else f"{v:.4g}"


def _ativo(estado: dict, id_: str) -> dict:
    if id_ not in estado["ativos"]:
        raise ErroTransicao(f"rompimento '{id_}' não está ativo (ativos: {sorted(estado['ativos'])})")
    return estado["ativos"][id_]
