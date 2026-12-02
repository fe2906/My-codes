"""
Caminhos e variáveis de ambiente do supervisor, num lugar só.

Tudo é calculado na hora da chamada (e não na importação), para que os testes e a demonstração possam
apontar o supervisor para pastas temporárias só trocando variáveis de ambiente.

| Variável                 | Para quê                                                                  |
|--------------------------|---------------------------------------------------------------------------|
| SUPERVISOR_INVENTARIO    | inventário dos serviços (padrão: config/servicos.json, senão o exemplo)   |
| SUPERVISOR_RUNTIME       | batimentos, estado do vigia, logs do vigia/guardião (padrão: disco local) |
| SUPERVISOR_DEMO          | pasta de um PM2 SIMULADO (demonstração e testes): nenhum comando real     |
| SUPERVISOR_SERVICO       | nome do serviço (o PM2 define para cada bot)                              |
| SUPERVISOR_INTERVALO     | intervalo do vigia, em segundos (padrão 60)                               |
"""
from __future__ import annotations

import os
import re
from pathlib import Path

# Sem Path.resolve(): num drive de rede mapeado, resolve() troca a letra do drive pelo caminho UNC (\\servidor\...),
# o que quebra comparações de caminho e algumas ferramentas. os.path.abspath mantém a letra.
RAIZ_PROJETO = Path(os.path.abspath(__file__)).parents[2]

NOME_VIGIA = "supervisor-vigia"
PREFIXO_MODULO_PM2 = "pm2-"          # módulos do próprio PM2 (ex.: pm2-logrotate) aparecem no jlist
_RE_VAR = re.compile(r"%([^%]+)%")


def pasta_runtime() -> Path:
    """Estado em disco LOCAL: uma queda do drive de rede (onde pode morar o código) não vira falso alarme."""
    env = os.environ.get("SUPERVISOR_RUNTIME")
    if env:
        return Path(os.path.abspath(os.path.expandvars(env)))
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "service-supervisor" if base else Path.home() / ".service-supervisor"


def arquivo_inventario() -> Path:
    env = os.environ.get("SUPERVISOR_INVENTARIO")
    if env:
        return Path(os.path.abspath(env))
    real = RAIZ_PROJETO / "config" / "servicos.json"
    return real if real.exists() else RAIZ_PROJETO / "config" / "servicos.example.json"


def arquivo_config_painel() -> Path:
    env = os.environ.get("SUPERVISOR_PAINEL_CONFIG")
    if env:
        return Path(os.path.abspath(env))
    real = RAIZ_PROJETO / "config" / "painel.json"
    return real if real.exists() else RAIZ_PROJETO / "config" / "painel.example.json"


def pasta_demo() -> Path | None:
    env = os.environ.get("SUPERVISOR_DEMO")
    return Path(os.path.abspath(env)) if env else None


def ecosystem() -> Path:
    return RAIZ_PROJETO / "ecosystem.config.js"


def intervalo_vigia() -> int:
    try:
        return max(5, int(os.environ.get("SUPERVISOR_INTERVALO", 60)))
    except ValueError:
        return 60


# ---- arquivos dentro do runtime -------------------------------------------------------------------
def pasta_batimentos() -> Path:
    return pasta_runtime() / "batimentos"


def pasta_fila_alertas() -> Path:
    return pasta_runtime() / "fila_alertas"


def pasta_uso() -> Path:
    return pasta_runtime() / "uso"


def arquivo_status() -> Path:
    return pasta_runtime() / "status.json"


def arquivo_estado_vigia() -> Path:
    return pasta_runtime() / "estado_vigia.json"


def arquivo_entregas() -> Path:
    return pasta_runtime() / "entregas.jsonl"


def log_vigia() -> Path:
    return pasta_runtime() / "vigia.log"


def log_guardiao() -> Path:
    return pasta_runtime() / "guardiao.log"


# ---- expansão de variáveis em caminhos do inventário ----------------------------------------------
def variaveis_extras() -> dict[str, str]:
    """Variáveis que valem nos caminhos do inventário mesmo sem estarem definidas no ambiente."""
    return {"SUPERVISOR_RUNTIME": str(pasta_runtime()), "SUPERVISOR_RAIZ": str(RAIZ_PROJETO)}


def expandir(texto: str | None, env: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Troca %VAR% pelo valor do ambiente. Devolve (texto, variáveis que NÃO existem).

    Uma variável inexistente fica como está (e é listada): trocar por vazio, como fazia o ecossistema original,
    transforma '%PASTA%\\python.exe' em '\\python.exe' e o PM2 falha em silêncio (spawn ENOENT com status 'online')."""
    base = {**variaveis_extras(), **(os.environ if env is None else env)}
    base_ci = {k.upper(): v for k, v in base.items()}        # no Windows os nomes de variável não diferenciam caixa
    faltando: list[str] = []

    def troca(m: re.Match) -> str:
        nome = m.group(1)
        valor = base_ci.get(nome.upper())
        if valor is None:
            faltando.append(nome)
            return m.group(0)
        return valor

    return _RE_VAR.sub(troca, str(texto or "")), faltando


def caminho_do_inventario(texto: str | None, relativo_a: Path | None = None) -> Path:
    """Caminho do inventário: expande %VAR% e, se for relativo, parte da raiz do projeto (como o ecosystem.config.js)."""
    expandido, _ = expandir(texto)
    p = Path(expandido)
    if not p.is_absolute():
        p = (relativo_a or RAIZ_PROJETO) / p
    return Path(os.path.abspath(p))
