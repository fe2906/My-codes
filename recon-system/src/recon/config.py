"""
Configuração: YAML -> dataclasses tipadas, com validação (chave desconhecida é erro).

Ordem de busca do arquivo: argumento explícito > variável de ambiente RECON_CONFIG >
config/config.yaml (local, fora do git) > config/config.example.yaml (exemplo versionado).

O registro de fundos (`fundos:`) é a tabela de-para entre as fontes: como cada fundo se chama no
XML do administrador, no sistema interno e no broker, e quais grupos de ativo contam como ação.
Credenciais não passam por aqui: o adapter REST lê URL e token de variáveis de ambiente.
"""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

# abspath (e não resolve()): em drive de rede mapeado, resolve() troca a letra pelo caminho UNC
RAIZ = Path(os.path.abspath(__file__)).parents[2]
ENV_CONFIG = "RECON_CONFIG"
BROKERS_VALIDOS = ("api_mock", "api_rest", "ibkr_csv")


class ErroConfig(ValueError):
    pass


@dataclass
class Tolerancias:
    quantidade: float = 0.5      # ações inteiras: diferença de 1 ação já é quebra
    valor_abs: float = 1.0       # na moeda do fundo
    valor_rel: float = 0.001     # fração do financeiro de referência (vale o maior dos dois)

    def valor_ok(self, diff: float, base: float) -> bool:
        return abs(diff) <= max(self.valor_abs, self.valor_rel * abs(base))

    def qtd_zero(self, q: float | None) -> bool:
        return q is None or abs(q) <= self.quantidade


@dataclass
class CotaOffshore:
    isin: str        # ISIN da linha <cotas> no XML do master
    entidade: str    # entidade do fundo offshore no sistema (NAV em USD)


@dataclass
class Fundo:
    chave: str
    nome: str
    arquivo_xml: str                  # nome do XML do administrador (sem data e extensão)
    entidade: str                     # entidade do fundo no sistema interno
    broker: str                       # api_mock | api_rest | ibkr_csv
    conta_broker: str
    moeda: str = "BRL"
    domestico: bool = True            # False = fundo offshore (sem títulos públicos)
    grupos_acao: tuple = ("Equity",)  # grupos do sistema que entram no book de ações
    filtro_pais: str | None = None    # opcional: restringe o book de ações a um país de risco
    cota_offshore: CotaOffshore | None = None


@dataclass
class Caminhos:
    carteiras_xml: Path
    broker_api_mock: Path
    extratos_ibkr: Path
    banco_sqlite: Path
    log: Path | None = None


@dataclass
class BrokerRestCfg:
    url_base_env: str = "RECON_BROKER_URL"
    token_env: str = "RECON_BROKER_TOKEN"
    endpoints: dict = field(default_factory=lambda: {"custodia": "/positions/custody",
                                                     "aluguel": "/positions/lending"})
    itens_por_pagina: int = 500
    timeout_s: float = 90
    aceitar_posicao_corrente: bool = False
    campos: dict = field(default_factory=dict)


@dataclass
class Config:
    host: str
    porta: int
    data_padrao: dt.date | None
    caminhos: Caminhos
    tolerancias: Tolerancias
    broker_api_rest: BrokerRestCfg
    fundos: dict[str, Fundo]
    arquivo: Path | None = None

    def fundo(self, chave: str) -> Fundo:
        try:
            return self.fundos[chave]
        except KeyError:
            raise KeyError(f"fundo '{chave}' não registrado (válidos: {', '.join(self.fundos)})") from None


# --------------------------------------------------------------------------------------------
def _validar_chaves(dados: dict, cls, contexto: str) -> None:
    validas = {f.name for f in fields(cls)}
    extras = set(dados) - validas
    if extras:
        raise ErroConfig(f"{contexto}: chave(s) desconhecida(s) {sorted(extras)}; válidas: {sorted(validas)}")


def _caminho(valor, obrigatorio=True) -> Path | None:
    if valor in (None, ""):
        if obrigatorio:
            raise ErroConfig("caminho obrigatório vazio")
        return None
    p = Path(str(valor))
    return p if p.is_absolute() else RAIZ / p


def _data(valor) -> dt.date | None:
    if valor in (None, ""):
        return None
    if isinstance(valor, dt.datetime):
        return valor.date()
    if isinstance(valor, dt.date):
        return valor
    return dt.date.fromisoformat(str(valor))


def _fundo(chave: str, dados: dict) -> Fundo:
    dados = dict(dados or {})
    _validar_chaves(dados, Fundo, f"fundos.{chave}")
    cota = dados.pop("cota_offshore", None)
    if cota:
        _validar_chaves(cota, CotaOffshore, f"fundos.{chave}.cota_offshore")
        cota = CotaOffshore(**cota)
    f = Fundo(chave=chave, cota_offshore=cota, **{k: v for k, v in dados.items() if k != "chave"})
    f.conta_broker = str(f.conta_broker)
    f.grupos_acao = tuple(f.grupos_acao)
    if f.broker not in BROKERS_VALIDOS:
        raise ErroConfig(f"fundos.{chave}.broker='{f.broker}' inválido; use {BROKERS_VALIDOS}")
    return f


def arquivo_padrao() -> Path:
    local = RAIZ / "config" / "config.yaml"
    return local if local.exists() else RAIZ / "config" / "config.example.yaml"


def carregar_config(caminho: str | Path | None = None) -> Config:
    arq = Path(caminho or os.environ.get(ENV_CONFIG) or arquivo_padrao())
    if not arq.exists():
        raise FileNotFoundError(f"config não encontrada: {arq}")
    bruto = yaml.safe_load(arq.read_text(encoding="utf-8")) or {}
    validas = {"servidor", "data_padrao", "caminhos", "tolerancias", "broker_api_rest", "fundos"}
    if set(bruto) - validas:
        raise ErroConfig(f"raiz: chave(s) desconhecida(s) {sorted(set(bruto) - validas)}")

    srv = bruto.get("servidor") or {}
    if set(srv) - {"host", "porta"}:
        raise ErroConfig(f"servidor: chave(s) desconhecida(s) {sorted(set(srv) - {'host', 'porta'})}")
    cam = bruto.get("caminhos") or {}
    _validar_chaves(cam, Caminhos, "caminhos")
    caminhos = Caminhos(
        carteiras_xml=_caminho(cam.get("carteiras_xml")),
        broker_api_mock=_caminho(cam.get("broker_api_mock")),
        extratos_ibkr=_caminho(cam.get("extratos_ibkr")),
        banco_sqlite=_caminho(cam.get("banco_sqlite")),
        log=_caminho(cam.get("log"), obrigatorio=False),
    )
    tol = bruto.get("tolerancias") or {}
    _validar_chaves(tol, Tolerancias, "tolerancias")
    rest = bruto.get("broker_api_rest") or {}
    _validar_chaves(rest, BrokerRestCfg, "broker_api_rest")

    fundos = {str(k): _fundo(str(k), v) for k, v in (bruto.get("fundos") or {}).items()}
    if not fundos:
        raise ErroConfig("nenhum fundo em 'fundos'")

    return Config(
        host=str(srv.get("host", "127.0.0.1")),
        porta=int(srv.get("porta", 8780)),
        data_padrao=_data(bruto.get("data_padrao")),
        caminhos=caminhos,
        tolerancias=Tolerancias(**tol),
        broker_api_rest=BrokerRestCfg(**rest),
        fundos=fundos,
        arquivo=arq,
    )
