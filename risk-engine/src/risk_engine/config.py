"""Leitura e validação da configuração (YAML -> dataclasses tipadas).

Chave desconhecida é erro: um erro de digitação na config não pode virar,
em silêncio, o valor padrão.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, get_args, get_origin, get_type_hints

import yaml

from .rotulos import nome_cenario

TRATAMENTOS_FALTANTES = {"zero", "proxy_beta"}


@dataclass
class DadosCfg:
    pasta: str = "exemplos"
    retornos: str = "retornos.csv"
    carteira: str = "carteira.csv"
    nav: str = "nav.csv"
    exposicoes: str = "exposicoes_hist.csv"
    movimentacoes: str = "movimentacoes.csv"
    tratamento_faltantes: str = "proxy_beta"
    serie_proxy: str = "IDX_AMPLO"


@dataclass
class SaidaCfg:
    pasta: str = "outputs"


@dataclass
class SinteticosCfg:
    seed: int = 7
    n_dias: int = 3150
    data_final: str = "2026-06-30"
    n_acoes: int = 20
    df_t: float = 5.0
    prob_entrar_stress: float = 0.008
    prob_sair_stress: float = 0.04
    mult_vol_stress: float = 2.3
    dias_ipo: int = 320
    dias_nav: int = 1260
    pl_inicial_fundo_a: float = 450e6
    pl_inicial_fundo_b: float = 180e6


@dataclass
class MercadoCfg:
    dias_ano: int = 252
    carteiras: list[str] = field(default_factory=list)
    janela_vol: int = 90
    confianca_var: float = 0.95
    benchmark_te: str = "IDX_AMPLO"
    benchmarks: list[str] = field(default_factory=list)
    ewma_lambda: float = 0.94
    ewma_janela: int = 90
    ewma_normalizar: bool = True
    es_janelas: list[int] = field(default_factory=list)
    es_confiancas: list[float] = field(default_factory=list)
    piores_dias_n: int = 20
    piores_dias_janela: int = 1764

    @property
    def cenarios(self) -> list[tuple[str, int, float]]:
        """[(nome, janela, confiança)], com o nome derivado dos próprios parâmetros."""
        return [(nome_cenario(j, c, self.dias_ano), int(j), float(c))
                for j, c in zip(self.es_janelas, self.es_confiancas)]


@dataclass
class LiquidezCfg:
    carteiras: list[str] = field(default_factory=list)
    consolidado: list[str] = field(default_factory=list)
    classes_acoes: list[str] = field(default_factory=lambda: ["acao"])
    classes_liquidez_imediata: list[str] = field(default_factory=list)
    participacoes_adv: list[float] = field(default_factory=lambda: [0.25, 1.0])
    participacao_curva: float = 0.25
    horizonte_max: int = 252
    horizontes_resumo: list[int] = field(default_factory=lambda: [1, 5, 21, 63])
    aum_inicio: float = 250e6
    aum_fim: float = 5e9
    aum_passo: float = 250e6

    @property
    def grade_aum(self) -> list[float]:
        n = int(round((self.aum_fim - self.aum_inicio) / self.aum_passo))
        return [self.aum_inicio + i * self.aum_passo for i in range(n + 1)]


@dataclass
class CaudaCfg:
    carteiras: list[str] = field(default_factory=list)
    evt_quantil_limiar: float = 0.90
    evt_min_excedentes: int = 50
    min_obs_cauda: int = 10


@dataclass
class PerfilLimites:
    """Limites de um perfil. None = sem limite daquele lado."""
    vol_max: float | None = None
    var_bps_max: float | None = None
    net_min: float | None = None
    net_max: float | None = None
    gross_min: float | None = None
    gross_max: float | None = None
    drawdown_max: float | None = None
    drawdown_gatilho_stop: float | None = None
    liquidez_dias_max: float | None = None
    liquidez_pct_min: float | None = None
    stop: dict[str, float | None] = field(default_factory=dict)


@dataclass
class AprovacaoCfg:
    justificadores: list[str] = field(default_factory=list)
    comite: list[str] = field(default_factory=list)
    aprovacoes_necessarias: int = 2


@dataclass
class LimitesCfg:
    janela_vol: int = 90
    ewma_lambda: float = 0.94
    ewma_semente: int = 60
    confianca_var: float = 0.95
    janela_drawdown: int | None = 252
    dias_historico: int = 504
    classes_exposicao: list[str] = field(default_factory=list)
    grupos_netting: dict[str, list[str]] = field(default_factory=dict)
    liquidez_participacao: float = 0.25
    liquidez_horizonte: int = 5
    fundos: dict[str, str] = field(default_factory=dict)
    perfis: dict[str, PerfilLimites] = field(default_factory=dict)
    aprovacao: AprovacaoCfg = field(default_factory=AprovacaoCfg)
    arquivo_estado: str = "outputs/estado_rompimentos.json"


@dataclass
class ResgatesCfg:
    fundo: str = "FUNDO_B"
    vertices_du: list[int] = field(default_factory=lambda: [1, 2, 3, 4, 5, 21, 42, 63])
    faixas_dias: list[int] = field(default_factory=lambda: [0, 5, 10, 20, 30, 60, 90, 180, 365])
    quantil_resgate: float = 0.95


@dataclass
class RelatorioCfg:
    arquivo: str = "relatorio.html"
    cenario_contribuicao_cauda: str = "es_1a_95"


@dataclass
class ParidadeCfg:
    tolerancia: float = 1e-9


@dataclass
class Config:
    dados: DadosCfg = field(default_factory=DadosCfg)
    saida: SaidaCfg = field(default_factory=SaidaCfg)
    sinteticos: SinteticosCfg = field(default_factory=SinteticosCfg)
    mercado: MercadoCfg = field(default_factory=MercadoCfg)
    liquidez: LiquidezCfg = field(default_factory=LiquidezCfg)
    cauda: CaudaCfg = field(default_factory=CaudaCfg)
    limites: LimitesCfg = field(default_factory=LimitesCfg)
    resgates: ResgatesCfg = field(default_factory=ResgatesCfg)
    relatorio: RelatorioCfg = field(default_factory=RelatorioCfg)
    paridade: ParidadeCfg = field(default_factory=ParidadeCfg)
    base_dir: Path = Path(".")
    arquivo: Path | None = None

    def caminho(self, relativo: str | Path) -> Path:
        p = Path(relativo)
        return p if p.is_absolute() else self.base_dir / p

    def entrada(self, nome_arquivo: str) -> Path:
        return self.caminho(Path(self.dados.pasta) / nome_arquivo)

    @property
    def pasta_saida(self) -> Path:
        return self.caminho(self.saida.pasta)


# ---------------------------------------------------------------------------
# construção recursiva
# ---------------------------------------------------------------------------
def _construir(tipo: Any, valor: Any, onde: str) -> Any:
    if valor is None:
        return None
    if is_dataclass(tipo):
        if not isinstance(valor, dict):
            raise ValueError(f"{onde}: esperado um bloco, veio {valor!r}")
        dicas = get_type_hints(tipo)
        nomes = {f.name for f in fields(tipo)}
        if tipo is Config:
            nomes -= {"base_dir", "arquivo"}  # preenchidos pelo carregador, não pela config
        desconhecidas = set(valor) - nomes
        if desconhecidas:
            raise ValueError(f"{onde}: chaves desconhecidas {sorted(desconhecidas)}")
        return tipo(**{k: _construir(dicas[k], v, f"{onde}.{k}") for k, v in valor.items()})
    origem = get_origin(tipo)
    if origem is dict:
        _, tipo_valor = get_args(tipo)
        if not isinstance(valor, dict):
            raise ValueError(f"{onde}: esperado um bloco chave: valor")
        return {k: _construir(tipo_valor, v, f"{onde}.{k}") for k, v in valor.items()}
    if origem is list:
        if not isinstance(valor, list):
            raise ValueError(f"{onde}: esperada uma lista [a, b], veio {valor!r}")
        return list(valor)
    args = get_args(tipo)
    if args and type(None) in args:  # X | None
        internos = [a for a in args if a is not type(None)]
        return _construir(internos[0], valor, onde) if len(internos) == 1 else valor
    return valor


def carregar_config(caminho: str | Path) -> Config:
    """Lê o YAML e devolve um `Config` validado. Caminhos relativos partem da pasta do projeto."""
    caminho = Path(caminho)
    with open(caminho, encoding="utf-8") as f:
        bruto = yaml.safe_load(f) or {}
    cfg: Config = _construir(Config, bruto, "config")
    # absolute() e não resolve(): num drive mapeado, resolve() trocaria a letra pelo caminho de rede
    cfg.arquivo = Path(os.path.abspath(caminho))
    cfg.base_dir = cfg.arquivo.parent.parent  # config/ fica dentro da pasta do projeto
    validar(cfg)
    return cfg


def validar(cfg: Config) -> None:
    d, m, lq, lim = cfg.dados, cfg.mercado, cfg.liquidez, cfg.limites
    if d.tratamento_faltantes not in TRATAMENTOS_FALTANTES:
        raise ValueError(f"dados.tratamento_faltantes deve ser um de {sorted(TRATAMENTOS_FALTANTES)}")
    if len(m.es_janelas) != len(m.es_confiancas) or not m.es_janelas:
        raise ValueError("mercado.es_janelas e mercado.es_confiancas: listas não vazias e do mesmo tamanho")
    for c in [m.confianca_var, lim.confianca_var, *m.es_confiancas]:
        if not 0.5 < c < 1:
            raise ValueError(f"confiança fora de (0,5; 1): {c}")
    if not 0 < m.ewma_lambda < 1 or not 0 < lim.ewma_lambda < 1:
        raise ValueError("lambda do EWMA deve estar em (0, 1)")
    nomes = [n for n, _, _ in m.cenarios]
    if len(set(nomes)) != len(nomes):
        raise ValueError(f"cenários de ES repetidos: {nomes}")
    if any(p <= 0 or p > 1 for p in lq.participacoes_adv + [lq.participacao_curva, lim.liquidez_participacao]):
        raise ValueError("participação no ADV deve estar em (0, 1]")
    grade = lq.grade_aum
    if lq.aum_passo <= 0 or len(set(grade)) != len(grade):
        raise ValueError("grade de AUM inválida (passo <= 0 ou tamanhos repetidos)")
    campos_perfil = {f.name for f in fields(PerfilLimites)} - {"stop"}
    for fundo, perfil in lim.fundos.items():
        if perfil not in lim.perfis:
            raise ValueError(f"limites.fundos.{fundo}: perfil '{perfil}' não existe em limites.perfis")
    for nome, p in lim.perfis.items():
        extras = set(p.stop) - campos_perfil
        if extras:
            raise ValueError(f"limites.perfis.{nome}.stop: chaves desconhecidas {sorted(extras)}")
    a = lim.aprovacao
    if a.aprovacoes_necessarias < 1 or a.aprovacoes_necessarias > len(a.comite):
        raise ValueError("limites.aprovacao.aprovacoes_necessarias deve estar entre 1 e o tamanho do comitê")
    if cfg.relatorio.cenario_contribuicao_cauda not in nomes:
        raise ValueError(f"relatorio.cenario_contribuicao_cauda deve ser um de {nomes}")
