"""Leitura e validação da configuração (YAML -> dataclasses tipadas).

Todos os parâmetros do pipeline ficam em `config/*.yaml`. Chave desconhecida é erro (evita erro de digitação
silencioso) e caminhos relativos partem da pasta do projeto, nunca do diretório corrente.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date
from pathlib import Path
from typing import Any, get_args, get_origin, get_type_hints

import yaml

ORIGENS_CVM = {"http", "local"}
FONTES_PRECO = {"yahoo", "csv"}
ESCALAS_LAMBDA = {"absoluta", "relativa"}


@dataclass
class PastasCfg:
    dados: str = "data"      # downloads da CVM, cache de preços e intermediários (parquet)
    saida: str = "saida"     # relatório HTML, tabelas CSV e log


@dataclass
class CvmCfg:
    origem: str = "http"                                  # http | local
    url_base: str = "https://dados.cvm.gov.br/dados/FI"
    pasta_local: str | None = None                        # espelho com o layout da CVM (origem: local)
    meses_cda: int = 14
    meses_inf_diario: int = 24
    meses_reprocessar: int = 4
    horas_revalidar: float = 12.0
    dias_cadastro: int = 7
    cadastro_legado: bool = True
    timeout_s: int = 180
    user_agent: str = "cvm-fund-holdings/1.0 (dados abertos CVM)"


@dataclass
class UniversoCfg:
    top_n: int = 200
    classificacao: str = "Ações"
    situacao: str = "Em Funcionamento Normal"
    cnpjs: list[str] = field(default_factory=list)


@dataclass
class CarteirasCfg:
    tipos_aplicacao_b3: list[str] = field(default_factory=lambda: [
        "Ações", "Certificado ou recibo de depósito de valores mobiliários", "Brazilian Depository Receipt"])
    tipos_ativo_exterior: list[str] = field(default_factory=lambda: [
        "Ação ordinária", "Ação preferencial", "Depository Receipt no Exterior(DR)"])
    paises_exterior: dict[str, str] = field(default_factory=lambda: {
        "USA": "US", "GBR": "LN", "CAN": "CN", "CHE": "SW", "HKG": "HK", "DEU": "GR", "FRA": "FP", "JPN": "JP"})
    equivalencias_bolsa: dict[str, str] = field(default_factory=lambda: {
        "UN": "US", "UW": "US", "UQ": "US", "UR": "US", "UA": "US", "UP": "US", "UV": "US"})
    profundidade_fic: int = 3


@dataclass
class YahooCfg:
    sufixo_b3: str = ".SA"
    sufixos_pais: dict[str, str] = field(default_factory=lambda: {
        "US": "", "LN": ".L", "CN": ".TO", "SW": ".SW", "HK": ".HK", "GR": ".DE", "FP": ".PA", "JP": ".T"})
    ajustar_proventos: bool = True
    lote: int = 50


@dataclass
class PrecosCfg:
    fonte: str = "yahoo"                 # yahoo | csv
    arquivo_csv: str | None = None
    dias_historico: int = 540
    dias_validade_cache: int = 1
    yahoo: YahooCfg = field(default_factory=YahooCfg)


@dataclass
class ConfiancaCfg:
    r2_min: float = 0.50
    r2_max: float = 0.97
    r2_centro: float = 0.75
    r2_largura: float = 0.15
    alpha_max: float = 0.10
    alpha_min: float = 0.01


@dataclass
class EstimadorCfg:
    lambda_ridge: float = 1.0
    escala_lambda: str = "absoluta"      # absoluta | relativa
    min_obs_cota: int = 10
    min_datas_comuns: int = 10
    cobertura_min_preco: float = 0.80
    min_obs_absoluto: int = 8
    ativos_por_obs: int = 3
    limiar_delta: float = 0.010
    max_iter: int = 200
    ftol: float = 1e-9
    confianca: ConfiancaCfg = field(default_factory=ConfiancaCfg)


@dataclass
class BacktestCfg:
    ativo: bool = True
    min_carteiras: int = 3
    limiar_movimento: float = 0.005
    top_k: int = 5


@dataclass
class RelatorioCfg:
    titulo: str = "Carteiras estimadas de fundos de ações"
    ranking_melhores: int = 50
    ranking_piores: int = 20
    limiar_delta_pp: float = 0.05
    max_linhas_ativo: int = 15
    max_detentores: int = 20


@dataclass
class Config:
    data_referencia: str | None = None   # "AAAA-MM-DD" fixa o "hoje" (execução reprodutível); null = hoje
    pastas: PastasCfg = field(default_factory=PastasCfg)
    cvm: CvmCfg = field(default_factory=CvmCfg)
    universo: UniversoCfg = field(default_factory=UniversoCfg)
    carteiras: CarteirasCfg = field(default_factory=CarteirasCfg)
    precos: PrecosCfg = field(default_factory=PrecosCfg)
    estimador: EstimadorCfg = field(default_factory=EstimadorCfg)
    backtest: BacktestCfg = field(default_factory=BacktestCfg)
    relatorio: RelatorioCfg = field(default_factory=RelatorioCfg)
    base_dir: Path = Path(".")

    # ---- caminhos resolvidos em relação à pasta do projeto ----
    def caminho(self, relativo: str | Path) -> Path:
        p = Path(relativo)
        return p if p.is_absolute() else self.base_dir / p

    @property
    def pasta_dados(self) -> Path:
        return self.caminho(self.pastas.dados)

    @property
    def pasta_zip(self) -> Path:
        return self.pasta_dados / "cvm" / "zip"

    @property
    def pasta_csv(self) -> Path:
        return self.pasta_dados / "cvm" / "csv"

    @property
    def pasta_processado(self) -> Path:
        return self.pasta_dados / "processado"

    @property
    def pasta_saida(self) -> Path:
        return self.caminho(self.pastas.saida)

    def criar_pastas(self) -> None:
        for p in (self.pasta_zip, self.pasta_csv, self.pasta_processado, self.pasta_saida):
            p.mkdir(parents=True, exist_ok=True)

    def hoje(self) -> date:
        return date.fromisoformat(str(self.data_referencia)) if self.data_referencia else date.today()


def _construir(tipo, valor):
    """Converte recursivamente os dicts do YAML para as dataclasses acima."""
    if valor is None:
        return None
    if is_dataclass(tipo):
        if not isinstance(valor, dict):
            raise ValueError(f"esperado um bloco para {tipo.__name__}, veio {valor!r}")
        dicas = get_type_hints(tipo)
        nomes = {f.name for f in fields(tipo)} - {"base_dir"}
        desconhecidas = set(valor) - nomes
        if desconhecidas:
            raise ValueError(f"chaves desconhecidas em {tipo.__name__}: {sorted(desconhecidas)}")
        return tipo(**{k: _construir(dicas[k], v) for k, v in valor.items()})
    origem = get_origin(tipo)
    if origem is not None and type(None) in get_args(tipo):  # X | None
        internos = [a for a in get_args(tipo) if a is not type(None)]
        return _construir(internos[0], valor) if len(internos) == 1 else valor
    return valor


def carregar_config(caminho: str | Path, base_dir: str | Path | None = None) -> Config:
    """Lê o YAML e devolve um `Config` validado.

    Caminhos relativos partem de `base_dir` (padrão: a pasta acima de `config/`, isto é, a raiz do projeto).
    """
    caminho = Path(caminho)
    with open(caminho, encoding="utf-8") as f:
        bruto: dict[str, Any] = yaml.safe_load(f) or {}
    cfg: Config = _construir(Config, bruto)
    cfg.base_dir = Path(base_dir).resolve() if base_dir else caminho.resolve().parent.parent
    if cfg.data_referencia is not None:
        cfg.data_referencia = str(cfg.data_referencia)
    validar(cfg)
    return cfg


def validar(cfg: Config) -> None:
    if cfg.data_referencia:
        date.fromisoformat(cfg.data_referencia)  # levanta ValueError se mal formatada
    if cfg.cvm.origem not in ORIGENS_CVM:
        raise ValueError(f"cvm.origem deve ser um de {sorted(ORIGENS_CVM)}")
    if cfg.cvm.origem == "local" and not cfg.cvm.pasta_local:
        raise ValueError("cvm.origem = local exige cvm.pasta_local")
    if min(cfg.cvm.meses_cda, cfg.cvm.meses_inf_diario) < 1 or cfg.cvm.meses_reprocessar < 0:
        raise ValueError("cvm.meses_cda e cvm.meses_inf_diario >= 1; cvm.meses_reprocessar >= 0")
    if cfg.universo.top_n < 1 and not cfg.universo.cnpjs:
        raise ValueError("universo.top_n deve ser >= 1 (ou informe universo.cnpjs)")
    if cfg.precos.fonte not in FONTES_PRECO:
        raise ValueError(f"precos.fonte deve ser um de {sorted(FONTES_PRECO)}")
    if cfg.precos.fonte == "csv" and not cfg.precos.arquivo_csv:
        raise ValueError("precos.fonte = csv exige precos.arquivo_csv")
    e = cfg.estimador
    if e.escala_lambda not in ESCALAS_LAMBDA:
        raise ValueError(f"estimador.escala_lambda deve ser um de {sorted(ESCALAS_LAMBDA)}")
    if e.lambda_ridge < 0:
        raise ValueError("estimador.lambda_ridge deve ser >= 0")
    if not 0 < e.cobertura_min_preco <= 1:
        raise ValueError("estimador.cobertura_min_preco deve estar em (0, 1]")
    c = e.confianca
    if not (0 <= c.alpha_min <= c.alpha_max <= 1):
        raise ValueError("estimador.confianca: 0 <= alpha_min <= alpha_max <= 1")
    if c.r2_largura <= 0 or c.r2_min > c.r2_max:
        raise ValueError("estimador.confianca: r2_largura > 0 e r2_min <= r2_max")
    if cfg.backtest.min_carteiras < 2 or cfg.backtest.top_k < 1:
        raise ValueError("backtest.min_carteiras >= 2 e backtest.top_k >= 1")
