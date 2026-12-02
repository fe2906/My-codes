"""Backtest walk-forward do estimador.

Para cada fundo e cada par de carteiras divulgadas consecutivas (m-1, m):
  - parte da carteira de m-1 e estima a de m usando só cotas e preços entre m-1 e m;
  - compara com a carteira efetivamente divulgada em m.
O benchmark "ingênuo" (naïve) é repetir a carteira de m-1.

Métricas por observação (pesos em 0..1):
  mae_w / mae_naive  erro absoluto médio de peso do modelo e do naïve (união dos ativos)
  ganho_vs_naive     mae_naive - mae_w (> 0 = o modelo ajudou)
  dir_acc            acerto de sinal, só entre os movimentos relevantes (|Δ real| > limiar) que o modelo previu
  cobertura          fração dos movimentos relevantes para os quais o modelo previu alguma variação
  corr_delta         correlação entre Δ estimado e Δ real
  topk_prec          dos k ativos com maior |Δ estimado| (≠ 0), quantos estão entre os k maiores |Δ real|
Quando o modelo não prevê nenhuma variação, dir_acc e topk_prec ficam indefinidos (NaN): ausência de
previsão não é contada como erro nem como acerto.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .config import BacktestCfg, EstimadorCfg
from .estimador import estimar_na_data

log = logging.getLogger(__name__)

TOL_PREVISAO = 1e-9   # |Δ estimado| acima disto conta como "o modelo previu uma variação"


def _pesos(carteira: pd.DataFrame) -> dict[str, float]:
    if carteira is None or carteira.empty:
        return {}
    v = carteira.groupby("CD_ATIVO")["VL_MERC_POS_FINAL"].sum()
    tot = v.sum()
    return (v / tot).to_dict() if tot > 0 else {}


def comparar(estimada: pd.DataFrame, real: pd.DataFrame, base: pd.DataFrame, cfg: BacktestCfg) -> dict:
    w_real, w_base = _pesos(real), _pesos(base)
    w_est = dict(zip(estimada["CD_ATIVO"], estimada["w_estimado"]))
    ativos = sorted(set(w_est) | set(w_real) | set(w_base))
    if not ativos or not w_real:
        return {}
    c = pd.DataFrame({"t": ativos})
    c["w_est"] = c["t"].map(w_est).fillna(0.0)
    c["w_real"] = c["t"].map(w_real).fillna(0.0)
    c["w_base"] = c["t"].map(w_base).fillna(0.0)
    c["d_est"] = c["w_est"] - c["w_base"]
    c["d_real"] = c["w_real"] - c["w_base"]
    previu = c["d_est"].abs() > TOL_PREVISAO

    mae_w = float((c["w_est"] - c["w_real"]).abs().mean())
    mae_naive = float((c["w_base"] - c["w_real"]).abs().mean())

    relevantes = c["d_real"].abs() > cfg.limiar_movimento
    n_rel = int(relevantes.sum())
    cobertura = float((relevantes & previu).sum() / n_rel) if n_rel else np.nan
    avaliaveis = c[relevantes & previu]
    dir_acc = float((np.sign(avaliaveis["d_est"]) == np.sign(avaliaveis["d_real"])).mean()) \
        if len(avaliaveis) else np.nan

    corr = np.nan
    if len(c) >= 3 and c["d_real"].std() > 1e-6 and c["d_est"].std() > 1e-6:
        corr = float(c["d_est"].corr(c["d_real"]))

    topk = np.nan
    cand = c[previu]
    if len(cand):
        k = cfg.top_k
        top_est = set(cand.assign(a=cand["d_est"].abs()).nlargest(k, "a")["t"])
        mov = c[c["d_real"].abs() > TOL_PREVISAO]
        top_real = set(mov.assign(a=mov["d_real"].abs()).nlargest(k, "a")["t"])
        topk = len(top_est & top_real) / len(top_est)

    return {"mae_w": mae_w, "mae_naive": mae_naive, "ganho_vs_naive": mae_naive - mae_w,
            "dir_acc": dir_acc, "cobertura": cobertura, "corr_delta": corr, "topk_prec": topk,
            "n_ativos": len(c), "n_movimentos_relevantes": n_rel, "n_previstos": int(previu.sum())}


def backtest_fundo(carteira_fundo: pd.DataFrame, cota: pd.Series | None, precos: pd.DataFrame,
                   cfg_est: EstimadorCfg, cfg_bt: BacktestCfg) -> list[dict]:
    datas = sorted(carteira_fundo["DT_COMPTC"].unique())
    if len(datas) < cfg_bt.min_carteiras:
        return []
    saida = []
    for d_base, d_alvo in zip(datas[:-1], datas[1:]):
        d_alvo = pd.Timestamp(d_alvo)
        est = estimar_na_data(carteira_fundo, cota, precos, d_alvo, cfg_est, data_corte=d_alvo)
        if est is None:
            continue
        m = comparar(est.carteira_estimada, carteira_fundo[carteira_fundo["DT_COMPTC"] == d_alvo],
                     carteira_fundo[carteira_fundo["DT_COMPTC"] == d_base], cfg_bt)
        if not m:
            continue
        m.update({"CNPJ_norm": est.cnpj, "data_base": pd.Timestamp(d_base), "data_alvo": d_alvo,
                  "n_obs_cota": est.n_obs_cota, "r2_fit": est.r2, "alpha": est.alpha,
                  "modelo_usado": est.modelo_usado})
        saida.append(m)
    return saida


def executar_backtest(carteiras_por_fundo: dict[str, pd.DataFrame], cotas_por_fundo: dict[str, pd.Series],
                      precos: pd.DataFrame, cfg_est: EstimadorCfg,
                      cfg_bt: BacktestCfg) -> tuple[pd.DataFrame, pd.DataFrame]:
    linhas = []
    for cnpj, carteira in carteiras_por_fundo.items():
        try:
            linhas.extend(backtest_fundo(carteira, cotas_por_fundo.get(cnpj), precos, cfg_est, cfg_bt))
        except Exception:  # um fundo com dado ruim não derruba o backtest inteiro
            log.exception("backtest falhou para %s", cnpj)
    if not linhas:
        log.warning("backtest: nenhuma observação (fundos com menos de %d carteiras?)", cfg_bt.min_carteiras)
        return pd.DataFrame(), pd.DataFrame()
    df = pd.DataFrame(linhas)
    por_fundo = df.groupby("CNPJ_norm").agg(
        n_observacoes=("data_alvo", "count"), mae_w_medio=("mae_w", "mean"),
        mae_naive_medio=("mae_naive", "mean"), ganho_medio=("ganho_vs_naive", "mean"),
        dir_acc_medio=("dir_acc", "mean"), cobertura_media=("cobertura", "mean"),
        corr_delta_medio=("corr_delta", "mean"), topk_prec_medio=("topk_prec", "mean"),
        r2_fit_medio=("r2_fit", "mean"), pct_modelo_usado=("modelo_usado", "mean"),
        n_ativos_medio=("n_ativos", "mean")).reset_index()
    log.info("Backtest: %d observações em %d fundos | MAE modelo %.4f vs naïve %.4f | regressão rodou em %.0f%%",
             len(df), len(por_fundo), df["mae_w"].mean(), df["mae_naive"].mean(), 100 * df["modelo_usado"].mean())
    return df, por_fundo
