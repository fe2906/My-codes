"""Orquestração: download -> universo -> dados (carteiras, cotas, preços) -> estimar -> backtest -> relatório.

Cada etapa grava seus resultados em `<pastas.dados>/processado/*.parquet` e a seguinte lê de lá, então dá para
rodar uma etapa isolada (ex.: só o relatório) sem refazer as anteriores.
"""
from __future__ import annotations

import logging
from datetime import timedelta

import pandas as pd

from . import backtest as bt
from . import carteiras as cart
from . import cotas as ct
from . import download, precos, relatorio, universo
from . import estado as est
from .config import Config
from .estimador import estimar_na_data

log = logging.getLogger(__name__)

ETAPAS = ("download", "universo", "dados", "estimar", "backtest", "relatorio")


def configurar_log(cfg: Config, nivel: int = logging.INFO) -> None:
    cfg.pasta_saida.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=nivel, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(cfg.pasta_saida / "execucao.log", encoding="utf-8")],
                        force=True)
    for ruidoso in ("urllib3", "peewee"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
    # o yfinance loga como ERROR cada ticker sem cobertura; o pipeline já resume isso num aviso próprio
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)


def _arq(cfg: Config, nome: str):
    return cfg.pasta_processado / f"{nome}.parquet"


def _ler(cfg: Config, nome: str, etapa: str) -> pd.DataFrame:
    caminho = _arq(cfg, nome)
    if not caminho.exists():
        raise FileNotFoundError(f"{caminho.name} não existe: rode a etapa '{etapa}' antes")
    return pd.read_parquet(caminho)


def _salvar(cfg: Config, nome: str, df: pd.DataFrame) -> None:
    cfg.pasta_processado.mkdir(parents=True, exist_ok=True)
    df.to_parquet(_arq(cfg, nome), index=False)


# --------------------------------------------------------------------------------------------------------------
def etapa_universo(cfg: Config) -> pd.DataFrame:
    u = universo.construir_universo(cfg)
    if u.empty:
        raise RuntimeError("universo vazio: confira universo.classificacao/situacao/cnpjs e o cadastro baixado")
    _salvar(cfg, "universo", u)
    return u


def etapa_dados(cfg: Config) -> None:
    u = _ler(cfg, "universo", "universo")
    cnpjs = set(u["CNPJ_norm"])
    carteiras, confid = cart.consolidar(cfg.pasta_csv, cfg.carteiras, cnpjs)
    if carteiras.empty:
        raise RuntimeError("nenhuma carteira encontrada para o universo (a CDA foi baixada?)")
    sem = cnpjs - set(carteiras["CNPJ_norm"])
    if sem:
        so_sigilo = sem & set(confid["CNPJ_norm"])
        log.warning("%d fundo(s) do universo sem carteira de ações na CDA da janela (%d com posições só sob "
                    "sigilo/CONFID): ficam fora da estimativa", len(sem), len(so_sigilo))
    _salvar(cfg, "carteiras", carteiras)
    _salvar(cfg, "confid", confid)

    cotas = ct.carregar_cotas(cfg.pasta_csv, cnpjs)
    _salvar(cfg, "cotas", cotas)

    inicio, fim = precos.janela_precos(cfg)
    inicio = min(inicio, (carteiras["DT_COMPTC"].min() - timedelta(days=10)).date())
    tickers = precos.tickers_das_carteiras(carteiras)
    fonte = precos.criar_fonte(cfg)
    log.info("Preços: %d ativos de %s a %s (fonte: %s)", len(tickers), inicio, fim, fonte.nome)
    px = precos.obter_precos(fonte, tickers, inicio, fim, cfg.pasta_processado, cfg.precos.dias_validade_cache)
    faltando = set(tickers) - set(px["ticker"])
    if faltando:
        log.warning("%d ativo(s) sem preço (ficam com o peso divulgado): %s", len(faltando),
                    ", ".join(sorted(faltando)[:15]) + (" ..." if len(faltando) > 15 else ""))
    _salvar(cfg, "precos", px)


def _carregar_insumos(cfg: Config):
    carteiras = _ler(cfg, "carteiras", "dados")
    carteiras["DT_COMPTC"] = pd.to_datetime(carteiras["DT_COMPTC"])
    cotas = _ler(cfg, "cotas", "dados")
    cotas["DT_COMPTC"] = pd.to_datetime(cotas["DT_COMPTC"])
    px = _ler(cfg, "precos", "dados")
    px["data"] = pd.to_datetime(px["data"])
    por_fundo = {c: g.sort_values("DT_COMPTC") for c, g in carteiras.groupby("CNPJ_norm")}
    return por_fundo, ct.series_por_fundo(cotas), precos.precos_largos(px)


def etapa_estimar(cfg: Config) -> tuple[pd.DataFrame, pd.DataFrame]:
    carteiras, cotas, px = _carregar_insumos(cfg)
    hoje = pd.Timestamp(cfg.hoje())
    resumo, linhas = [], []
    for cnpj, cart_fundo in carteiras.items():
        try:
            r = estimar_na_data(cart_fundo, cotas.get(cnpj), px, hoje, cfg.estimador)
        except Exception:
            log.exception("estimativa falhou para %s", cnpj)
            continue
        if r is None:
            continue
        datas = sorted(d for d in cart_fundo["DT_COMPTC"].unique() if d < r.data_base)
        resumo.append({"CNPJ_norm": cnpj, "data_base": r.data_base, "data_alvo": r.data_alvo,
                       "data_anterior": pd.Timestamp(datas[-1]) if datas else pd.NaT, "valor_base": r.valor_base,
                       "n_obs_cota": r.n_obs_cota, "r2": r.r2, "alpha": r.alpha, "modelo_usado": r.modelo_usado,
                       "motivo": r.motivo})
        linhas.append(r.carteira_estimada.assign(CNPJ_norm=cnpj))
    if not resumo:
        raise RuntimeError("nenhum fundo estimado")
    df_resumo = pd.DataFrame(resumo)
    df_est = pd.concat(linhas, ignore_index=True)[["CNPJ_norm", "CD_ATIVO", "w_anterior", "w_estimado", "delta_pp"]]
    _salvar(cfg, "estimativas_resumo", df_resumo)
    _salvar(cfg, "estimativas", df_est)

    # tabela para planilha (separador ';' e decimal ',', como o Excel em português espera)
    u = _ler(cfg, "universo", "universo")[["CNPJ_norm", "Nome", "GESTOR"]]
    tabela = df_est.merge(df_resumo[["CNPJ_norm", "data_base", "data_alvo", "modelo_usado"]], on="CNPJ_norm") \
                   .merge(u, on="CNPJ_norm", how="left")
    tabela = tabela[["CNPJ_norm", "Nome", "GESTOR", "data_base", "data_alvo", "modelo_usado", "CD_ATIVO",
                     "w_anterior", "w_estimado", "delta_pp"]]
    tabela.to_csv(cfg.pasta_saida / "carteiras_estimadas.csv", sep=";", decimal=",", index=False,
                  encoding="utf-8-sig", date_format="%Y-%m-%d")
    n_mod = int(df_resumo["modelo_usado"].sum())
    log.info("Estimados %d fundos (regressão em %d; os demais repetem a última carteira divulgada)",
             len(df_resumo), n_mod)
    return df_resumo, df_est


def etapa_backtest(cfg: Config) -> None:
    carteiras, cotas, px = _carregar_insumos(cfg)
    df, por_fundo = bt.executar_backtest(carteiras, cotas, px, cfg.estimador, cfg.backtest)
    if df.empty:
        for nome in ("backtest", "backtest_por_fundo"):
            _arq(cfg, nome).unlink(missing_ok=True)
        return
    _salvar(cfg, "backtest", df)
    _salvar(cfg, "backtest_por_fundo", por_fundo)
    df.to_csv(cfg.pasta_saida / "backtest.csv", sep=";", decimal=",", index=False, encoding="utf-8-sig",
              date_format="%Y-%m-%d")


def executar(cfg: Config, etapas: list[str] | tuple[str, ...] | None = None, forcar_cadastro: bool = False) -> dict:
    etapas = list(etapas or ETAPAS)
    if not cfg.backtest.ativo and "backtest" in etapas:
        etapas.remove("backtest")
    cfg.criar_pastas()
    arq_estado = cfg.pasta_dados / "estado.json"
    estado = est.carregar(arq_estado)
    log.info("=== início | data de referência %s | etapas: %s ===", cfg.hoje(), ", ".join(etapas))
    saida: dict = {}
    try:
        for etapa in ETAPAS:
            if etapa not in etapas:
                continue
            log.info("--- %s ---", etapa)
            if etapa == "download":
                saida["download"] = download.executar(cfg, estado, forcar_cadastro)
            elif etapa == "universo":
                saida["universo"] = len(etapa_universo(cfg))
            elif etapa == "dados":
                etapa_dados(cfg)
            elif etapa == "estimar":
                saida["estimados"] = len(etapa_estimar(cfg)[0])
            elif etapa == "backtest":
                etapa_backtest(cfg)
            elif etapa == "relatorio":
                saida["relatorio"] = relatorio.gerar_relatorio(cfg)
            est.marcar(estado, etapa)
    finally:
        est.salvar(arq_estado, estado)
    log.info("=== fim ===")
    return saida
