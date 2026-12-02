"""Estimação da carteira atual de um fundo a partir da última carteira divulgada e da cota diária.

Modelo (análise de estilo de Sharpe com regularização para a carteira divulgada):

    r_cota[t] = sum_i w_i * r_i[t] + ruído              (t = dias desde a última carteira divulgada)

    w* = argmin ||r_cota - X w||^2 + lambda * ||w - w0||^2     s.a.  w >= 0,  sum(w) = 1

em que X são os retornos diários das ações da última carteira divulgada e w0 os pesos divulgados.

Pós-processamento (conservador, herdado do método original):
  1. confiança por R²: o resultado só é usado quando o R² do ajuste cai numa faixa "plausível"
     (R² baixo = sem sinal; R² altíssimo = sobreajuste com poucas observações). Dentro da faixa, o peso dado
     ao modelo (alpha) segue uma parábola com máximo `alpha_max` em `r2_centro`;
  2. mistura: w = alpha * w* + (1 - alpha) * w0;
  3. esparsidade: variações menores que `limiar_delta` voltam ao peso divulgado (poucas ações mudam por mês).
Na falta de dados suficientes o resultado é a própria carteira divulgada, com o motivo registrado.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from .config import ConfiancaCfg, EstimadorCfg

log = logging.getLogger(__name__)


@dataclass
class ResultadoEstimativa:
    cnpj: str
    data_base: pd.Timestamp          # data da carteira divulgada usada como ponto de partida
    data_alvo: pd.Timestamp          # data para a qual a carteira é estimada
    valor_base: float                # R$ em ações na carteira base
    n_obs_cota: int
    r2: float | None
    alpha: float                     # peso efetivamente dado ao modelo (0 = carteira divulgada)
    modelo_usado: bool               # a regressão rodou (havia dados suficientes)
    motivo: str                      # por que não rodou (vazio quando rodou)
    carteira_base: pd.DataFrame      # CD_ATIVO, DS_ATIVO, QT_POS_FINAL, VL_MERC_POS_FINAL, peso, origem, detentores
    carteira_estimada: pd.DataFrame  # CD_ATIVO, w_anterior, w_estimado, delta_pp


# --------------------------------------------------------------------------------------------------------------
# peças numéricas (puras, testadas isoladamente)
# --------------------------------------------------------------------------------------------------------------
def resolver_pesos(y: np.ndarray, X: np.ndarray, w0: np.ndarray, lam: float,
                   max_iter: int = 200, ftol: float = 1e-9) -> tuple[np.ndarray, bool]:
    """Mínimos quadrados com penalidade ridge em direção a w0, w >= 0 e soma 1 (SLSQP)."""
    n = X.shape[1]

    def objetivo(w):
        r = y - X @ w
        d = w - w0
        return float(r @ r + lam * (d @ d))

    def gradiente(w):
        return -2.0 * X.T @ (y - X @ w) + 2.0 * lam * (w - w0)

    restr = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0, "jac": lambda w: np.ones(n)}]
    res = minimize(objetivo, w0, jac=gradiente, bounds=[(0.0, 1.0)] * n, constraints=restr,
                   method="SLSQP", options={"maxiter": max_iter, "ftol": ftol})
    if not res.success:
        return w0.copy(), False
    w = np.clip(res.x, 0.0, None)
    s = w.sum()
    return (w / s, True) if s > 0 else (w0.copy(), False)


def calcular_r2(y: np.ndarray, y_hat: np.ndarray) -> float:
    ss_tot = float(((y - y.mean()) ** 2).sum())
    if ss_tot < 1e-8:              # cota praticamente constante: R² não tem significado
        return 0.0
    r2 = 1.0 - float(((y - y_hat) ** 2).sum()) / ss_tot
    return max(-1.0, min(1.0, r2))


def fator_confianca(r2: float | None, c: ConfiancaCfg) -> float:
    """Peso do modelo (alpha) em função do R²: parábola com máximo alpha_max em r2_centro, zero fora da faixa."""
    if r2 is None or not np.isfinite(r2) or r2 < c.r2_min or r2 > c.r2_max:
        return 0.0
    confianca = max(0.0, 1.0 - ((r2 - c.r2_centro) / c.r2_largura) ** 2)
    alpha = c.alpha_max * confianca
    return alpha if alpha >= c.alpha_min else 0.0


def misturar(w_est: np.ndarray, w0: np.ndarray, alpha: float) -> np.ndarray:
    if alpha <= 0:
        return w0.copy()
    w = alpha * w_est + (1.0 - alpha) * w0
    s = w.sum()
    return w / s if s > 0 else w0.copy()


def zerar_deltas_pequenos(w: np.ndarray, w0: np.ndarray, limiar: float) -> np.ndarray:
    """Variações abaixo de `limiar` voltam EXATAMENTE ao peso divulgado; só as mantidas são reescaladas."""
    manter = np.abs(w - w0) >= limiar
    if not manter.any():
        return w0.copy()
    novo = w0.copy()
    alvo = 1.0 - w0[~manter].sum()
    soma = w[manter].sum()
    if soma <= 0 or alvo <= 0:
        return w0.copy()
    novo[manter] = w[manter] * alvo / soma
    return novo


# --------------------------------------------------------------------------------------------------------------
# estimação de um fundo numa data
# --------------------------------------------------------------------------------------------------------------
def pesos_da_carteira(posicoes: pd.DataFrame) -> pd.DataFrame:
    """Agrega por ativo e calcula o peso de cada um no total em ações."""
    agg = {"DS_ATIVO": "first", "QT_POS_FINAL": "sum", "VL_MERC_POS_FINAL": "sum"}
    for c in ("origem", "detentores"):
        if c in posicoes.columns:
            agg[c] = lambda s: "+".join(sorted({x for v in s.dropna() for x in str(v).split("+")}))
    base = posicoes.groupby("CD_ATIVO", as_index=False).agg(agg)
    total = base["VL_MERC_POS_FINAL"].sum()
    base["peso"] = base["VL_MERC_POS_FINAL"] / total if total > 0 else np.nan
    return base.sort_values("peso", ascending=False).reset_index(drop=True)


def _resultado(cnpj, base, data_base, data_alvo, w_novo: dict | None, n_obs=0, r2=None, alpha=0.0,
               modelo_usado=False, motivo="") -> ResultadoEstimativa:
    w_ant = dict(zip(base["CD_ATIVO"], base["peso"]))
    w_new = w_novo or w_ant
    est = pd.DataFrame({"CD_ATIVO": list(w_ant),
                        "w_anterior": [float(w_ant[t]) for t in w_ant],
                        "w_estimado": [float(w_new.get(t, w_ant[t])) for t in w_ant]})
    est["delta_pp"] = (est["w_estimado"] - est["w_anterior"]) * 100.0
    est = est.reindex(est["delta_pp"].abs().sort_values(ascending=False).index).reset_index(drop=True)
    return ResultadoEstimativa(cnpj=cnpj, data_base=pd.Timestamp(data_base), data_alvo=pd.Timestamp(data_alvo),
                               valor_base=float(base["VL_MERC_POS_FINAL"].sum()), n_obs_cota=int(n_obs),
                               r2=None if r2 is None else float(r2), alpha=float(alpha),
                               modelo_usado=modelo_usado, motivo=motivo, carteira_base=base, carteira_estimada=est)


def estimar_na_data(carteira_fundo: pd.DataFrame, cota: pd.Series | None, precos: pd.DataFrame,
                    data_alvo: pd.Timestamp, cfg: EstimadorCfg,
                    data_corte: pd.Timestamp | None = None) -> ResultadoEstimativa | None:
    """Estima a carteira do fundo em `data_alvo`.

    Ponto de partida: a carteira divulgada mais recente com data < `data_corte` (padrão: `data_alvo`).
    No backtest, `data_corte = data_alvo` garante que a carteira da própria data-alvo nunca é usada.
    `precos` está no formato largo (data x ticker) e `cota` é a série de cota do fundo indexada por data.
    """
    data_alvo = pd.Timestamp(data_alvo)
    corte = pd.Timestamp(data_corte) if data_corte is not None else data_alvo
    if carteira_fundo.empty:
        return None
    cnpj = str(carteira_fundo["CNPJ_norm"].iloc[0])
    anteriores = carteira_fundo[carteira_fundo["DT_COMPTC"] < corte]
    if anteriores.empty:
        return None
    data_base = anteriores["DT_COMPTC"].max()
    base = pesos_da_carteira(anteriores[anteriores["DT_COMPTC"] == data_base])
    if base.empty or not base["VL_MERC_POS_FINAL"].sum() > 0:
        return None

    def so_divulgada(motivo, **kw):
        return _resultado(cnpj, base, data_base, data_alvo, None, motivo=motivo, **kw)

    if cota is None or cota.empty:
        return so_divulgada("sem cota no informe diário")
    q = cota[(cota.index >= data_base) & (cota.index <= data_alvo)]
    if len(q) < cfg.min_obs_cota:
        return so_divulgada(f"poucas observações de cota ({len(q)} < {cfg.min_obs_cota})")

    tickers = [t for t in base["CD_ATIVO"] if t in precos.columns]
    if not tickers:
        return so_divulgada("sem preço para os ativos da carteira")
    px = precos.loc[(precos.index >= data_base) & (precos.index <= data_alvo), tickers]
    comuns = q.index.intersection(px.index)
    if len(comuns) < cfg.min_datas_comuns:
        return so_divulgada(f"poucas datas com cota e preço ({len(comuns)} < {cfg.min_datas_comuns})")

    q = q.reindex(comuns).ffill()
    px = px.reindex(comuns).ffill()
    r_q = q.pct_change(fill_method=None).dropna()
    r_px = px.pct_change(fill_method=None).reindex(r_q.index)
    validos = [t for t in tickers if r_px[t].notna().mean() >= cfg.cobertura_min_preco]
    if not validos:
        return so_divulgada("ativos sem histórico de preço suficiente")
    r_px = r_px[validos].fillna(0.0)

    peso_base = base.set_index("CD_ATIVO")["peso"]
    w0 = peso_base.reindex(validos).fillna(0.0).to_numpy()
    w0 = w0 / w0.sum() if w0.sum() > 0 else np.full(len(validos), 1.0 / len(validos))
    y, X = r_q.to_numpy(), r_px.to_numpy()

    n_obs, n_ativos = X.shape
    min_obs = max(cfg.min_obs_absoluto, n_ativos // cfg.ativos_por_obs)
    if n_obs < min_obs:
        return so_divulgada(f"observações insuficientes ({n_obs} < {min_obs})", n_obs=n_obs)

    lam = cfg.lambda_ridge
    if cfg.escala_lambda == "relativa":   # lambda em unidades da variância média dos retornos
        lam *= float(np.mean(np.sum(X ** 2, axis=0)))
    w_ols, ok = resolver_pesos(y, X, w0, lam, cfg.max_iter, cfg.ftol)
    if not ok:
        log.debug("%s: otimizador não convergiu; mantida a carteira divulgada", cnpj)
    r2 = calcular_r2(y, X @ w_ols)
    alpha = fator_confianca(r2, cfg.confianca) if ok else 0.0
    w_sub = zerar_deltas_pequenos(misturar(w_ols, w0, alpha), w0, cfg.limiar_delta)

    # volta para a carteira inteira: os ativos sem preço mantêm o peso divulgado e os demais dividem a massa
    massa = float(peso_base.reindex(validos).sum())
    w_novo = dict(peso_base)
    w_novo.update({t: float(w_sub[i]) * massa for i, t in enumerate(validos)})
    return _resultado(cnpj, base, data_base, data_alvo, w_novo, n_obs=n_obs, r2=r2, alpha=alpha,
                      modelo_usado=True)
