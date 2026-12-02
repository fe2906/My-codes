"""Backtest walk-forward com rebalanceamento a cada `horizonte` dias e re-otimização anual por regime."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from .carteira import calcular_pesos, montar_carteira, retorno_periodo
from .config import Config
from .dados import DadosMercado
from .features import montar_base_ml, variacao_pct
from .modelo import ler_parametros, prever_probabilidade, salvar_parametros
from .otimizacao import otimizar_hiperparametros
from .regimes import encontrar_periodo_regime_anterior, identificar_regimes_markov

log = logging.getLogger(__name__)

ARQ_CARTEIRA, ARQ_POSICOES, ARQ_PROBS = "carteira.csv", "posicoes.csv", "probabilidades.csv"


@dataclass
class ResultadoRebalance:
    data: pd.Timestamp                 # entrada (preço de fechamento desta data)
    data_fim: pd.Timestamp             # saída, `horizonte` pregões depois
    probabilidades: pd.Series          # P(alta) estimada com dados até a véspera
    ativos: list[str] = field(default_factory=list)
    pesos: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))
    retornos: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))
    retorno_bruto: float = 0.0
    retorno_liquido: float = 0.0


@dataclass
class ResultadosBacktest:
    carteira: pd.DataFrame        # índice data_fim: data_rebalance, retorno_bruto, retorno, cumulativo
    posicoes: pd.DataFrame        # data_rebalance, data_fim, ticker, peso, retorno
    probabilidades: pd.DataFrame  # data_rebalance, ticker, probabilidade
    parametros_finais: dict[str, Any]

    @property
    def vazio(self) -> bool:
        return self.carteira.empty


# ---------------------------------------------------------------------------
# Probabilidades e um passo de rebalanceamento
# ---------------------------------------------------------------------------
def calcular_probabilidades(dados: DadosMercado, data_previsao: pd.Timestamp, params: dict[str, Any],
                            cfg: Config, tratamento_nan: str | None = None) -> pd.Series:
    """P(alta) de cada ativo do universo, treinando só com dados até `data_previsao`."""
    probs: dict[str, float] = {}
    for ativo in dados.universo:
        preco = dados.precos[ativo].loc[:data_previsao]
        if preco.empty or preco.isna().all():
            continue
        try:
            base = montar_base_ml(preco, dados.benchmarks.reindex(preco.index).ffill(), cfg.features, cfg.modelo,
                                  eh_taxa=ativo in cfg.dados.ativos_taxa, tratamento_nan=tratamento_nan)
            if base.empty or len(base) < cfg.modelo.min_amostras or data_previsao not in base.index:
                continue
            probs[ativo] = prever_probabilidade(base, data_previsao, params, cfg.modelo)
        except Exception as e:  # um ativo com problema não derruba o rebalanceamento
            log.warning("probabilidade de %s em %s ignorada: %s", ativo, data_previsao.date(), e)
    return pd.Series(probs, dtype=float).dropna()


def simular_rebalance(data: pd.Timestamp, dados: DadosMercado, params: dict[str, Any],
                      cfg: Config) -> ResultadoRebalance | None:
    """Prevê com dados até a véspera, monta a carteira em `data` e mede o retorno até `data_fim`."""
    indice = dados.precos.index
    idx = indice.get_loc(data)
    if idx < 1:
        return None
    h = cfg.modelo.horizonte
    data_previsao = indice[idx - 1]
    data_fim = indice[idx + h] if idx + h < len(indice) else indice[-1]

    probs = calcular_probabilidades(dados, data_previsao, params, cfg)
    resultado = ResultadoRebalance(data=data, data_fim=data_fim, probabilidades=probs)
    if probs.empty:
        return resultado

    regime = dados.precos.get(cfg.dados.benchmark_regime)
    ativos = montar_carteira(probs, dados.precos, regime, data_previsao, cfg.carteira.prob_minima,
                             aplicar_filtro=True, cfg=cfg.carteira)
    if not ativos:
        return resultado

    pesos = calcular_pesos(ativos, cfg.carteira.peso_maximo)
    retornos, bruto, liquido = retorno_periodo(dados.precos, pesos, data, data_fim, cfg.carteira.custo_por_rebalance)
    resultado.ativos, resultado.pesos, resultado.retornos = ativos, pesos, retornos
    resultado.retorno_bruto, resultado.retorno_liquido = bruto, liquido
    return resultado


# ---------------------------------------------------------------------------
# Hiperparâmetros por ano
# ---------------------------------------------------------------------------
def parametros_do_ano(ano: int, data: pd.Timestamp, dados: DadosMercado, retornos_regime: pd.Series,
                      params_atuais: dict[str, Any], cfg: Config) -> dict[str, Any]:
    """Carrega best_params_<ano>.csv; se não existir, re-otimiza no último período do regime atual."""
    arquivo = cfg.pasta_parametros / f"best_params_{ano}.csv"
    carregados = ler_parametros(arquivo)
    if carregados is not None:
        log.info("parâmetros de %d carregados de %s", ano, arquivo)
        return carregados
    if cfg.otimizacao.trials <= 0:
        log.info("sem best_params_%d.csv e otimização desligada: mantendo parâmetros anteriores", ano)
        return params_atuais

    fim_otim = data - pd.Timedelta(days=1)
    regimes = identificar_regimes_markov(retornos_regime.loc[:fim_otim], cfg.regimes.k_regimes, cfg.regimes.min_periodos)
    periodo = None
    if regimes is not None and not regimes.empty:
        regime_atual = int(regimes.iloc[-1])
        log.info("regime em %s: %s", fim_otim.date(), "bull" if regime_atual == 1 else "bear")
        periodo = encontrar_periodo_regime_anterior(regimes, fim_otim, regime_atual, cfg.otimizacao.min_anos_regime,
                                                    cfg.regimes.observacoes_por_ano)
    if periodo:
        inicio, fim = periodo
    else:
        inicio = max(fim_otim - pd.DateOffset(years=cfg.otimizacao.anos_fallback), dados.precos.index.min())
        fim = fim_otim
        log.info("sem período de regime adequado: otimizando de %s a %s", inicio.date(), fim.date())

    janela = (dados.precos.index >= inicio) & (dados.precos.index <= fim)
    if janela.sum() < cfg.modelo.janela_treino:
        log.warning("período de otimização com %d pregões (< janela de treino): mantendo parâmetros anteriores",
                    janela.sum())
        return params_atuais
    novos = otimizar_hiperparametros(dados.precos[janela], dados.benchmarks[janela], dados.universo, cfg)
    if not novos:
        log.warning("otimização de %d falhou: mantendo parâmetros anteriores", ano)
        return params_atuais
    salvar_parametros(novos, arquivo)
    return novos


def parametros_iniciais(dados: DadosMercado, cfg: Config) -> dict[str, Any]:
    """best_params_initial.csv, ou otimização nos primeiros `anos_iniciais`, ou os padrões do config."""
    arquivo = cfg.pasta_parametros / "best_params_initial.csv"
    carregados = ler_parametros(arquivo)
    if carregados is not None:
        return carregados
    padrao = {**cfg.modelo.parametros_fixos, **cfg.modelo.parametros_padrao}
    if not cfg.otimizacao.ativa or cfg.otimizacao.trials <= 0:
        return padrao
    inicio = dados.precos.index.min()
    fim = min(inicio + pd.DateOffset(years=cfg.otimizacao.anos_iniciais), dados.precos.index[-cfg.modelo.horizonte - 1])
    janela = (dados.precos.index >= inicio) & (dados.precos.index <= fim)
    if janela.sum() < cfg.modelo.janela_treino:
        return padrao
    otimizados = otimizar_hiperparametros(dados.precos[janela], dados.benchmarks[janela], dados.universo, cfg)
    if not otimizados:
        return padrao
    salvar_parametros(otimizados, arquivo)
    return otimizados


# ---------------------------------------------------------------------------
# Loop principal
# ---------------------------------------------------------------------------
def datas_de_rebalanceamento(indice: pd.DatetimeIndex, cfg: Config) -> pd.DatetimeIndex:
    """A partir do primeiro dia com histórico suficiente, uma data a cada `horizonte` pregões."""
    h = cfg.modelo.horizonte
    minimo = cfg.modelo.janela_treino + h + 50
    return indice[minimo:][::h]


def serie_regime(dados: DadosMercado, cfg: Config, datas_simuladas: pd.DatetimeIndex) -> pd.Series | None:
    """Retornos do benchmark de regime amostrados a cada `horizonte` pregões, na mesma grade dos
    rebalanceamentos: todo o histórico (`regimes.historico_completo`) ou só as datas simuladas (original)."""
    col = cfg.dados.benchmark_regime
    if col not in dados.precos.columns:
        return None
    if cfg.regimes.historico_completo:
        h = cfg.modelo.horizonte
        inicio = (cfg.modelo.janela_treino + h + 50) % h
        grade = dados.precos.index[inicio::h]
        grade = grade[grade <= datas_simuladas.max()]
    else:
        grade = datas_simuladas
    return variacao_pct(dados.precos.reindex(grade).dropna(how="all")[col]).dropna()


def executar_backtest(dados: DadosMercado, params_iniciais: dict[str, Any], cfg: Config,
                      retomar: bool = True, ultimas: int | None = None) -> ResultadosBacktest:
    """Backtest completo. Com `retomar`, continua de onde os CSVs da pasta de saída pararam.

    `ultimas`: simula só os N últimos rebalanceamentos (útil para testar rápido).
    """
    datas = datas_de_rebalanceamento(dados.precos.index, cfg)
    if datas.empty:
        raise ValueError("histórico insuficiente para qualquer rebalanceamento")
    if ultimas:
        datas = datas[-ultimas:]

    anteriores = carregar_resultados(cfg.pasta_saida) if retomar else None
    if anteriores is not None and not anteriores.vazio:
        ultima = anteriores.carteira["data_rebalance"].max()
        datas = datas[datas > ultima]
        log.info("retomando após %s: %d rebalanceamentos novos", ultima.date(), len(datas))
        if datas.empty:
            return anteriores
    log.info("backtest: %d rebalanceamentos de %s a %s", len(datas), datas[0].date(), datas[-1].date())

    retornos_regime = serie_regime(dados, cfg, datas)
    if retornos_regime is None:
        log.warning("benchmark de regime '%s' ausente: re-otimização anual desligada", cfg.dados.benchmark_regime)

    params = dict(params_iniciais)
    ultimo_ano = datas[0].year - 1
    resultados: list[ResultadoRebalance] = []
    for i, data in enumerate(datas, 1):
        if cfg.otimizacao.ativa and data.year > ultimo_ano and retornos_regime is not None:
            params = parametros_do_ano(data.year, data, dados, retornos_regime, params, cfg)
            ultimo_ano = data.year
        try:
            res = simular_rebalance(data, dados, params, cfg)
        except Exception:
            # mesmo tratamento do original: período sem posição (retorno 0), com o erro registrado
            log.exception("erro no rebalanceamento de %s: período registrado sem posição", data.date())
            idx = dados.precos.index.get_loc(data)
            fim = dados.precos.index[min(idx + cfg.modelo.horizonte, len(dados.precos.index) - 1)]
            res = ResultadoRebalance(data=data, data_fim=fim, probabilidades=pd.Series(dtype=float))
        if res is not None:
            resultados.append(res)
        if i % 25 == 0 or i == len(datas):
            log.info("rebalanceamento %d/%d (%s)", i, len(datas), data.date())

    novos = consolidar(resultados, params)
    final = juntar(anteriores, novos) if anteriores is not None and not anteriores.vazio else novos
    salvar_resultados(final, cfg.pasta_saida)
    return final


# ---------------------------------------------------------------------------
# Consolidação e persistência
# ---------------------------------------------------------------------------
def consolidar(resultados: list[ResultadoRebalance], params: dict[str, Any]) -> ResultadosBacktest:
    carteira = pd.DataFrame(
        [{"data_fim": r.data_fim, "data_rebalance": r.data, "retorno_bruto": r.retorno_bruto,
          "retorno": r.retorno_liquido} for r in resultados],
        columns=["data_fim", "data_rebalance", "retorno_bruto", "retorno"])
    posicoes = pd.DataFrame(
        [{"data_rebalance": r.data, "data_fim": r.data_fim, "ticker": t, "peso": float(r.pesos[t]),
          "retorno": float(r.retornos[t])} for r in resultados for t in r.ativos],
        columns=["data_rebalance", "data_fim", "ticker", "peso", "retorno"])
    probs = pd.DataFrame(
        [{"data_rebalance": r.data, "ticker": t, "probabilidade": p}
         for r in resultados for t, p in r.probabilidades.items()],
        columns=["data_rebalance", "ticker", "probabilidade"])
    return ResultadosBacktest(_finalizar_carteira(carteira.set_index("data_fim")), posicoes, probs, params)


def _finalizar_carteira(carteira: pd.DataFrame) -> pd.DataFrame:
    if carteira.empty:
        return carteira.assign(cumulativo=pd.Series(dtype=float))
    carteira = carteira.sort_index()
    carteira = carteira[~carteira.index.duplicated(keep="last")]   # últimos períodos podem terminar no mesmo dia
    carteira["retorno"] = carteira["retorno"].fillna(0.0)
    carteira["cumulativo"] = (1 + carteira["retorno"]).cumprod()
    carteira.index.name = "data_fim"
    return carteira


def juntar(a: ResultadosBacktest, b: ResultadosBacktest) -> ResultadosBacktest:
    carteira = pd.concat([a.carteira.drop(columns="cumulativo"), b.carteira.drop(columns="cumulativo")])
    return ResultadosBacktest(_finalizar_carteira(carteira),
                              pd.concat([a.posicoes, b.posicoes], ignore_index=True),
                              pd.concat([a.probabilidades, b.probabilidades], ignore_index=True),
                              b.parametros_finais or a.parametros_finais)


def salvar_resultados(res: ResultadosBacktest, pasta: Path) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    res.carteira.to_csv(pasta / ARQ_CARTEIRA)
    res.posicoes.to_csv(pasta / ARQ_POSICOES, index=False)
    res.probabilidades.to_csv(pasta / ARQ_PROBS, index=False)
    log.info("resultados do backtest salvos em %s", pasta)


def carregar_resultados(pasta: Path) -> ResultadosBacktest | None:
    arquivos = [pasta / ARQ_CARTEIRA, pasta / ARQ_POSICOES, pasta / ARQ_PROBS]
    if not all(a.exists() for a in arquivos):
        return None
    carteira = pd.read_csv(arquivos[0], index_col="data_fim", parse_dates=["data_fim", "data_rebalance"])
    posicoes = pd.read_csv(arquivos[1], parse_dates=["data_rebalance", "data_fim"])
    probs = pd.read_csv(arquivos[2], parse_dates=["data_rebalance"])
    return ResultadosBacktest(carteira, posicoes, probs, {})
