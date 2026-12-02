"""
Inventário dos serviços (servicos.json): leitura e validação.

A validação roda em `supervisor validar`, antes de `supervisor adicionar/iniciar` e no guardião. Ela pega antes
de chegar ao PM2 os erros que o PM2 não mostra direito, como o interpretador inexistente: o PM2 marca o processo
como 'online' mesmo quando o spawn falhou com ENOENT.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import caminhos
from .regras import TIPOS_BATIMENTO, hora_do_dia

RE_NOME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
RE_MEMORIA = re.compile(r"^\d+(\.\d+)?[KMG]$", re.I)
RE_CRON_CAMPO = re.compile(r"^[\d*/,\-]+$")
RE_SEGREDO = re.compile(r"senha|password|passwd|secret|segredo|token|api[_-]?key|credencial", re.I)
RE_SO_VARIAVEL = re.compile(r"^%[^%]+%$")
TIPOS_CANAL = ("log", "arquivo", "email", "webhook")
NIVEIS = ("info", "aviso", "grave", "critico")
CAMPOS_SERVICO = {"nome", "descricao", "ativo", "pasta", "python", "script", "modulo", "args", "reinicio_diario",
                  "memoria_max", "batimento", "env"}


class InventarioInvalido(ValueError):
    """O arquivo não existe ou não é um JSON no formato esperado."""


@dataclass(frozen=True)
class Problema:
    nivel: str          # "erro" (o serviço não deve subir) ou "aviso"
    onde: str           # ex.: "servicos[2] (coletor-precos).python"
    texto: str

    def __str__(self) -> str:
        return f"{self.nivel.upper():5} {self.onde}: {self.texto}"


def carregar(caminho: Path | None = None) -> dict:
    caminho = Path(caminho or caminhos.arquivo_inventario())
    try:
        inv = json.loads(caminho.read_text(encoding="utf-8-sig"))      # -sig: aceita o BOM do Bloco de Notas
    except FileNotFoundError as e:
        raise InventarioInvalido(f"inventário não encontrado: {caminho}") from e
    except (OSError, ValueError) as e:
        raise InventarioInvalido(f"inventário ilegível ({caminho.name}): {e}") from e
    if not isinstance(inv, dict) or not isinstance(inv.get("servicos"), list):
        raise InventarioInvalido(f"{caminho.name}: esperava um objeto com a lista 'servicos'")
    return inv


def servicos_ativos(inv: dict) -> list[dict]:
    return [s for s in inv.get("servicos", []) if isinstance(s, dict) and s.get("ativo", True) is not False]


def nomes_esperados(inv: dict) -> list[str]:
    """O que deve estar no PM2: os serviços ativos e o vigia (que mora no ecosystem.config.js)."""
    return [s["nome"] for s in servicos_ativos(inv) if s.get("nome")] + [caminhos.NOME_VIGIA]


def resolver_python(s: dict, inv: dict, env: dict | None = None) -> tuple[str | None, list[str]]:
    """Caminho do interpretador de um serviço (ou None) e as variáveis %VAR% que não existem."""
    bruto = s.get("python") or inv.get("python_padrao") or "python"
    texto, faltando = caminhos.expandir(bruto, env)
    if faltando:
        return None, faltando
    if os.path.dirname(texto):                          # caminho (absoluto ou relativo à raiz)
        p = caminhos.caminho_do_inventario(texto)
        return (str(p) if p.exists() else None), []
    return shutil.which(texto), []


def _validar_canais(canais, out: list[Problema]) -> None:
    if canais is None:
        return
    if not isinstance(canais, list):
        out.append(Problema("erro", "alertas.canais", "precisa ser uma lista"))
        return
    nomes = set()
    for i, c in enumerate(canais):
        onde = f"alertas.canais[{i}]"
        if not isinstance(c, dict):
            out.append(Problema("erro", onde, "precisa ser um objeto"))
            continue
        tipo = c.get("tipo")
        if tipo not in TIPOS_CANAL:
            out.append(Problema("erro", f"{onde}.tipo", f"'{tipo}' não existe (use {', '.join(TIPOS_CANAL)})"))
        nome = c.get("nome") or tipo
        if nome in nomes:
            out.append(Problema("erro", f"{onde}.nome", f"nome repetido: {nome}"))
        nomes.add(nome)
        if c.get("nivel_minimo", "info") not in NIVEIS:
            out.append(Problema("erro", f"{onde}.nivel_minimo", f"use um de {', '.join(NIVEIS)}"))
        for k, v in c.items():                           # senha/URL com token só por variável de ambiente
            if RE_SEGREDO.search(k) and not k.endswith("_env") and v:
                out.append(Problema("erro", f"{onde}.{k}", "segredo escrito no arquivo: use uma variável de ambiente (campo *_env)"))
        if tipo == "webhook" and c.get("url"):
            out.append(Problema("erro", f"{onde}.url", "a URL de webhook costuma conter o token: use 'url_env'"))


def validar(inv: dict, verificar_arquivos: bool = True, env: dict | None = None) -> list[Problema]:
    """Lista de problemas (vazia = tudo certo). Não levanta exceção."""
    out: list[Problema] = []
    if not isinstance(inv, dict):
        return [Problema("erro", "(raiz)", "o inventário precisa ser um objeto JSON")]
    alertas = inv.get("alertas") or {}
    if not isinstance(alertas, dict):
        out.append(Problema("erro", "alertas", "precisa ser um objeto"))
        alertas = {}
    if alertas.get("resumo_diario") and hora_do_dia(alertas["resumo_diario"]) is None:
        out.append(Problema("erro", "alertas.resumo_diario", f"horário inválido: {alertas['resumo_diario']!r} (use HH:MM)"))
    for campo, minimo in (("repetir_alerta_horas", 0.1), ("reinicios_para_alertar_por_hora", 1)):
        v = alertas.get(campo)
        if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v < minimo):
            out.append(Problema("erro", f"alertas.{campo}", f"precisa ser um número >= {minimo}"))
    _validar_canais(alertas.get("canais"), out)

    servicos = inv.get("servicos")
    if not isinstance(servicos, list):
        return out + [Problema("erro", "servicos", "precisa ser uma lista")]
    vistos: set[str] = set()
    for i, s in enumerate(servicos):
        if not isinstance(s, dict):
            out.append(Problema("erro", f"servicos[{i}]", "precisa ser um objeto"))
            continue
        nome = s.get("nome")
        onde = f"servicos[{i}] ({nome})" if nome else f"servicos[{i}]"
        if not isinstance(nome, str) or not RE_NOME.match(nome):
            out.append(Problema("erro", f"{onde}.nome", "obrigatório: minúsculas, números, '-' ou '_', sem espaço (até 48)"))
        elif nome in vistos:
            out.append(Problema("erro", f"{onde}.nome", "nome repetido"))
        elif nome == caminhos.NOME_VIGIA or nome.startswith(caminhos.PREFIXO_MODULO_PM2):
            out.append(Problema("erro", f"{onde}.nome", "nome reservado (vigia ou módulo do PM2)"))
        vistos.add(nome if isinstance(nome, str) else "")
        for k in s:
            if k not in CAMPOS_SERVICO and not k.startswith("_"):
                out.append(Problema("aviso", f"{onde}.{k}", "campo desconhecido (ignorado)"))
        if "ativo" in s and not isinstance(s["ativo"], bool):
            out.append(Problema("erro", f"{onde}.ativo", "use true ou false"))
        if bool(s.get("script")) == bool(s.get("modulo")):
            out.append(Problema("erro", onde, "informe 'script' (arquivo .py) ou 'modulo' (python -m), um dos dois"))
        if not s.get("pasta"):
            out.append(Problema("erro", f"{onde}.pasta", "obrigatório (pasta de trabalho do bot)"))
        if s.get("args") is not None and not (isinstance(s["args"], list) and all(isinstance(a, str) for a in s["args"])):
            out.append(Problema("erro", f"{onde}.args", "lista de textos"))
        if s.get("memoria_max") and not RE_MEMORIA.match(str(s["memoria_max"])):
            out.append(Problema("erro", f"{onde}.memoria_max", "formato do PM2, ex.: '300M' ou '1G'"))
        cron = s.get("reinicio_diario")
        if cron and (len(str(cron).split()) != 5 or not all(RE_CRON_CAMPO.match(c) for c in str(cron).split())):
            out.append(Problema("erro", f"{onde}.reinicio_diario", "cron de 5 campos, ex.: '0 5 * * *'"))
        bat = s.get("batimento") or {"tipo": "nenhum"}
        if not isinstance(bat, dict) or bat.get("tipo", "nenhum") not in TIPOS_BATIMENTO:
            out.append(Problema("erro", f"{onde}.batimento.tipo", f"use {', '.join(TIPOS_BATIMENTO)}"))
        else:
            for campo, minimo in (("max_min", 0.5), ("tolerancia_inicio_min", 0)):
                v = bat.get(campo)
                if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v < minimo):
                    out.append(Problema("erro", f"{onde}.batimento.{campo}", f"número >= {minimo}"))
            if bat.get("tipo") == "arquivo" and not bat.get("caminho"):
                out.append(Problema("erro", f"{onde}.batimento.caminho", "obrigatório no tipo 'arquivo'"))
            if bat.get("tipo") == "nenhum" and s.get("ativo", True):
                out.append(Problema("aviso", f"{onde}.batimento", "sem batimento o vigia não percebe o bot travado (só a queda)"))
        envs = s.get("env") or {}
        if not isinstance(envs, dict):
            out.append(Problema("erro", f"{onde}.env", "precisa ser um objeto"))
            envs = {}
        for k, v in envs.items():
            if not isinstance(v, str):
                out.append(Problema("erro", f"{onde}.env.{k}", "valor precisa ser texto"))
            elif RE_SEGREDO.search(k) and v and not RE_SO_VARIAVEL.match(v):
                out.append(Problema("erro", f"{onde}.env.{k}",
                                    "segredo escrito no inventário: deixe só a referência, ex.: \"%MINHA_SENHA%\""))

        # interpretador e arquivos (o que o PM2 só descobriria em silêncio)
        if s.get("ativo", True) is False:
            continue
        py, faltando = resolver_python(s, inv, env)
        if faltando:
            out.append(Problema("erro", f"{onde}.python", f"variável de ambiente inexistente: {', '.join(faltando)}"))
        elif verificar_arquivos and py is None:
            out.append(Problema("erro", f"{onde}.python", "interpretador não encontrado (o PM2 mostraria 'online' sem o processo existir)"))
        elif py and "windowsapps" in py.lower():
            out.append(Problema("aviso", f"{onde}.python", "é o atalho da Microsoft Store (WindowsApps): use o caminho do python.exe real"))
        if not verificar_arquivos or not s.get("pasta"):
            continue
        _, faltando_pasta = caminhos.expandir(s["pasta"], env)
        if faltando_pasta:
            out.append(Problema("erro", f"{onde}.pasta", f"variável de ambiente inexistente: {', '.join(faltando_pasta)}"))
            continue
        pasta = caminhos.caminho_do_inventario(s["pasta"])
        if not pasta.is_dir():
            out.append(Problema("erro", f"{onde}.pasta", f"pasta não encontrada: {pasta}"))
        elif s.get("script") and not (pasta / s["script"]).is_file():
            out.append(Problema("erro", f"{onde}.script", f"arquivo não encontrado: {pasta / s['script']}"))
    return out


def bloqueados(problemas: list[Problema]) -> set[str]:
    """Serviços com erro no próprio bloco (não devem ser iniciados). Erro só nos campos globais não bloqueia."""
    out = set()
    for p in problemas:
        m = re.match(r"^servicos\[\d+\] \(([^)]+)\)", p.onde)
        if p.nivel == "erro" and m:
            out.add(m.group(1))
    return out


def tem_erro(problemas: list[Problema], nome: str | None = None) -> bool:
    """Há erro (no inventário todo, ou só no serviço `nome` e nos campos globais)?"""
    for p in problemas:
        if p.nivel != "erro":
            continue
        if nome is None or not p.onde.startswith("servicos[") or f"({nome})" in p.onde:
            return True
    return False
