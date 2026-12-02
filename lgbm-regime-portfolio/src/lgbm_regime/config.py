"""Leitura e validação do arquivo de configuração (YAML -> dataclasses tipadas)."""
from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, get_args, get_origin, get_type_hints

import yaml

TRATAMENTOS_NAN = {"zerar", "descartar_linhas", "so_com_preco"}
ROTULOS_SEM_FUTURO = {"zero", "descartar"}


@dataclass
class SerieCorrelacao:
    coluna: str
    tipo: str = "retorno"  # retorno | diferenca


@dataclass
class DadosCfg:
    arquivo: str
    data_inicio: str = "2017-01-01"
    benchmarks: list[str] = field(default_factory=list)
    nao_negociaveis: list[str] = field(default_factory=list)
    ativos_taxa: list[str] = field(default_factory=list)
    benchmark_regime: str = "IBOV"
    coluna_cdi: str | None = "CDI"


@dataclass
class FeaturesCfg:
    janela_correlacao: int = 60
    correlacoes: dict[str, SerieCorrelacao] = field(default_factory=dict)


@dataclass
class ModeloCfg:
    horizonte: int = 5
    janela_treino: int = 252
    retorno_alvo: float = 0.002
    early_stopping: int = 25
    fracao_validacao: float = 0.15
    min_amostras: int = 50
    tratamento_nan: str = "so_com_preco"
    rotulo_sem_futuro: str = "descartar"
    parametros_fixos: dict[str, Any] = field(default_factory=dict)
    parametros_padrao: dict[str, Any] = field(default_factory=dict)


@dataclass
class OtimizacaoCfg:
    ativa: bool = True
    trials: int = 500
    seed: int | None = 42
    folds: int = 4
    anos_iniciais: int = 2
    anos_fallback: int = 1
    min_anos_regime: float = 1.0
    espaco_busca: dict[str, list] = field(default_factory=dict)


@dataclass
class RegimesCfg:
    k_regimes: int = 2
    min_periodos: int = 6
    observacoes_por_ano: float = 50.4
    historico_completo: bool = True   # False (original): só as datas que estão sendo simuladas


@dataclass
class FiltroCorrelacaoCfg:
    ativo: bool = True
    lookback_dias: int = 60
    min_ativos: int = 3
    vol_lookback_dias: int = 60
    vol_historico_dias: int = 252
    quantil_vol_baixa: float = 0.25
    quantil_vol_alta: float = 0.75
    limiar_vol_alta: float = 0.40
    limiar_vol_media: float = 0.55
    limiar_vol_baixa: float = 0.70


@dataclass
class CarteiraCfg:
    prob_minima: float = 0.55
    max_ativos: int = 10
    peso_maximo: float = 0.10
    custo_por_rebalance: float = 0.0005
    filtro_correlacao: FiltroCorrelacaoCfg = field(default_factory=FiltroCorrelacaoCfg)


@dataclass
class RecomendacaoCfg:
    prob_minima: float = 0.55
    aplicar_filtro_correlacao: bool = True
    tratamento_nan: str | None = None  # None = igual ao modelo


@dataclass
class RelatoriosCfg:
    benchmarks_grafico: list[str] = field(default_factory=list)
    janela_rolling: int = 60


@dataclass
class SaidaCfg:
    pasta: str = "outputs"
    pasta_parametros: str = "outputs/parametros"


@dataclass
class Config:
    dados: DadosCfg
    features: FeaturesCfg = field(default_factory=FeaturesCfg)
    modelo: ModeloCfg = field(default_factory=ModeloCfg)
    otimizacao: OtimizacaoCfg = field(default_factory=OtimizacaoCfg)
    regimes: RegimesCfg = field(default_factory=RegimesCfg)
    carteira: CarteiraCfg = field(default_factory=CarteiraCfg)
    recomendacao: RecomendacaoCfg = field(default_factory=RecomendacaoCfg)
    relatorios: RelatoriosCfg = field(default_factory=RelatoriosCfg)
    saida: SaidaCfg = field(default_factory=SaidaCfg)
    base_dir: Path = Path(".")

    # ---- caminhos resolvidos em relação à pasta do projeto ----
    def caminho(self, relativo: str) -> Path:
        p = Path(relativo)
        return p if p.is_absolute() else self.base_dir / p

    @property
    def pasta_saida(self) -> Path:
        return self.caminho(self.saida.pasta)

    @property
    def pasta_parametros(self) -> Path:
        return self.caminho(self.saida.pasta_parametros)

    @property
    def colunas_fora_do_universo(self) -> list[str]:
        return list(dict.fromkeys(self.dados.benchmarks + self.dados.nao_negociaveis))


def _construir(tipo, valor):
    """Converte recursivamente dicts do YAML para as dataclasses acima."""
    if valor is None:
        return None
    if is_dataclass(tipo):
        if not isinstance(valor, dict):
            raise ValueError(f"esperado um bloco para {tipo.__name__}, veio {valor!r}")
        dicas = get_type_hints(tipo)
        nomes = {f.name for f in fields(tipo)}
        desconhecidas = set(valor) - nomes
        if desconhecidas:
            raise ValueError(f"chaves desconhecidas em {tipo.__name__}: {sorted(desconhecidas)}")
        return tipo(**{k: _construir(dicas[k], v) for k, v in valor.items()})
    origem = get_origin(tipo)
    if origem is dict:
        _, tipo_valor = get_args(tipo)
        return {k: _construir(tipo_valor, v) for k, v in valor.items()}
    if origem is not None and type(None) in get_args(tipo):  # Optional[...]
        internos = [a for a in get_args(tipo) if a is not type(None)]
        return _construir(internos[0], valor) if len(internos) == 1 else valor
    return valor


def carregar_config(caminho: str | Path) -> Config:
    """Lê o YAML e devolve um `Config` validado. Caminhos relativos partem da pasta do projeto."""
    caminho = Path(caminho)
    with open(caminho, encoding="utf-8") as f:
        bruto = yaml.safe_load(f) or {}
    cfg: Config = _construir(Config, bruto)
    cfg.base_dir = caminho.resolve().parent.parent  # config/ fica dentro da pasta do projeto
    validar(cfg)
    return cfg


def validar(cfg: Config) -> None:
    m = cfg.modelo
    if m.tratamento_nan not in TRATAMENTOS_NAN:
        raise ValueError(f"modelo.tratamento_nan deve ser um de {sorted(TRATAMENTOS_NAN)}")
    if cfg.recomendacao.tratamento_nan not in TRATAMENTOS_NAN | {None}:
        raise ValueError(f"recomendacao.tratamento_nan deve ser um de {sorted(TRATAMENTOS_NAN)} ou null")
    if m.rotulo_sem_futuro not in ROTULOS_SEM_FUTURO:
        raise ValueError(f"modelo.rotulo_sem_futuro deve ser um de {sorted(ROTULOS_SEM_FUTURO)}")
    if m.horizonte < 1 or m.janela_treino < 30:
        raise ValueError("horizonte >= 1 e janela_treino >= 30")
    if not 0 < cfg.carteira.peso_maximo <= 1:
        raise ValueError("carteira.peso_maximo deve estar em (0, 1]")
    for nome, s in cfg.features.correlacoes.items():
        if s.tipo not in {"retorno", "diferenca"}:
            raise ValueError(f"features.correlacoes.{nome}.tipo deve ser 'retorno' ou 'diferenca'")
