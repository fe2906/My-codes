"""Controle de limites: vol realizada, VaR EWMA em bps, exposição líquida/bruta com netting
do hedge de índice, liquidez e drawdown, com modo stop.

Os limites vêm da config (perfis por fundo). Quando o drawdown passa do gatilho, o fundo
entra em modo stop e valem os limites do bloco `stop` do perfil (cada chave substitui a do
modo normal; as que não aparecem continuam iguais). Faixas min/max são sempre explícitas:
no modo stop nunca se transforma um teto em piso.
"""
from __future__ import annotations

import logging
from dataclasses import asdict

import numpy as np
import pandas as pd
from scipy.stats import norm

from .config import Config, PerfilLimites
from .liquidez import curva_liquidacao, dias_para_zerar

log = logging.getLogger(__name__)

# métrica -> (descrição, campo do limite mínimo, campo do limite máximo)
METRICAS: dict[str, tuple[str, str | None, str | None]] = {
    "vol_anual": ("Vol realizada anualizada", None, "vol_max"),
    "var_ewma_bps": ("VaR EWMA 1 dia (bps do PL)", None, "var_bps_max"),
    "net": ("Exposição líquida (% do PL)", "net_min", "net_max"),
    "gross": ("Exposição bruta (% do PL)", "gross_min", "gross_max"),
    "drawdown": ("Drawdown desde o pico", None, "drawdown_max"),
    "liquidez_dias_max": ("Maior prazo para zerar uma posição (pregões)", None, "liquidez_dias_max"),
    "liquidez_pct": ("% da carteira liquidável no horizonte", "liquidez_pct_min", None),
}


# ---------------------------------------------------------------------------
# métricas
# ---------------------------------------------------------------------------
def vol_realizada(ret: pd.Series, janela: int, dias_ano: int = 252) -> pd.Series:
    """Desvio padrão amostral (ddof=1, igual ao núcleo) anualizado, em janela móvel."""
    return ret.rolling(janela).std(ddof=1) * np.sqrt(dias_ano)


def var_ewma_bps(ret: pd.Series, lam: float, semente: int, conf: float) -> pd.Series:
    """VaR paramétrico EWMA de 1 dia, em bps.

    sigma2_semente = variância amostral dos primeiros `semente` retornos; a recursão
    sigma2_t = lambda sigma2_{t-1} + (1 - lambda) r_t^2 começa no retorno seguinte, então
    nenhum dia entra duas vezes. O valor em t é a previsão para t+1 com informação até t.
    """
    r = ret.dropna()
    out = pd.Series(np.nan, index=ret.index)
    if len(r) <= semente:
        return out
    x = r.to_numpy(dtype=float)
    s2 = float(np.var(x[:semente], ddof=1))
    var = np.full(len(x), np.nan)
    for t in range(semente, len(x)):
        s2 = lam * s2 + (1 - lam) * x[t] ** 2
        var[t] = s2
    out.loc[r.index] = norm.ppf(conf) * np.sqrt(var) * 1e4
    return out


def perda_desde_pico(cota: pd.Series, janela: int | None) -> pd.Series:
    """Drawdown como perda positiva. janela=None: pico desde o início (high-water mark)."""
    pico = cota.cummax() if janela is None else cota.rolling(int(janela), min_periods=1).max()
    return -(cota / pico - 1.0)


def exposicao_posicoes(pos: pd.DataFrame, classes: list[str], grupos: dict[str, list[str]]) -> tuple[float, float]:
    """(net, gross) em R$. Ativos de um mesmo grupo de netting (ex.: ETF de índice comprado +
    futuro de índice vendido) são somados antes: o grupo entra no gross pelo módulo do saldo."""
    p = pos[pos["classe"].isin(classes)]
    em_grupo = {a for ativos in grupos.values() for a in ativos}
    soltos = p[~p["ativo"].isin(em_grupo)]["notional"]
    saldos = [p.loc[p["ativo"].isin(ativos), "notional"].sum() for ativos in grupos.values()]
    net = float(soltos.sum() + sum(saldos))
    gross = float(soltos.abs().sum() + sum(abs(s) for s in saldos))
    return net, gross


def exposicao_historica(expo: pd.DataFrame, grupos: dict[str, list[str]]) -> pd.DataFrame:
    """Net e gross diários (R$) a partir dos agregados: long/short de ações e saldo de cada grupo."""
    cols = [f"net_{g}" for g in grupos]
    faltam = [c for c in ["long_acoes", "short_acoes", *cols] if c not in expo.columns]
    if faltam:
        raise ValueError(f"colunas ausentes em exposicoes_hist: {faltam}")
    out = expo[["data", "carteira"]].copy()
    out["net_rs"] = expo["long_acoes"] - expo["short_acoes"] + expo[cols].sum(axis=1)
    out["gross_rs"] = expo["long_acoes"] + expo["short_acoes"] + expo[cols].abs().sum(axis=1)
    return out


def limites_vigentes(perfil: PerfilLimites, em_stop: bool) -> dict[str, float | None]:
    lim = {k: v for k, v in asdict(perfil).items() if k != "stop"}
    if em_stop:
        lim.update(perfil.stop)
    return lim


def classificar(valor: float, lo: float | None, hi: float | None) -> str:
    if valor is None or not np.isfinite(valor):
        return "n/d"
    if lo is None and hi is None:
        return "sem limite"
    if (lo is not None and valor < lo) or (hi is not None and valor > hi):
        return "ROMPIDO"
    return "OK"


# ---------------------------------------------------------------------------
# avaliação por fundo
# ---------------------------------------------------------------------------
def avaliar_fundo(fundo: str, cfg: Config, nav: pd.DataFrame, expo: pd.DataFrame,
                  carteira: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    L, lq = cfg.limites, cfg.liquidez
    perfil_nome = L.fundos[fundo]
    perfil = L.perfis[perfil_nome]
    g = nav[nav["carteira"] == fundo].sort_values("data").set_index("data")
    if g.empty:
        raise ValueError(f"sem cota/PL para {fundo}")
    ret = g["cota"].pct_change()
    hist = pd.DataFrame({
        "cota": g["cota"], "pl": g["pl"],
        "vol_anual": vol_realizada(ret, L.janela_vol, cfg.mercado.dias_ano),
        "var_ewma_bps": var_ewma_bps(ret, L.ewma_lambda, L.ewma_semente, L.confianca_var),
        "drawdown": perda_desde_pico(g["cota"], L.janela_drawdown),
    })
    eh = exposicao_historica(expo[expo["carteira"] == fundo], L.grupos_netting).set_index("data")
    hist = hist.join(eh[["net_rs", "gross_rs"]], how="left")
    hist["net"] = hist["net_rs"] / hist["pl"]
    hist["gross"] = hist["gross_rs"] / hist["pl"]

    data_ref, pl = hist.index[-1], float(hist["pl"].iloc[-1])
    pos = carteira[carteira["carteira"] == fundo]
    net_rs, gross_rs = exposicao_posicoes(pos, L.classes_exposicao, L.grupos_netting)
    acoes = pos[pos["classe"].isin(lq.classes_acoes)]
    dias = dias_para_zerar(acoes["quantidade"], acoes["adv_30d"], L.liquidez_participacao)
    curva = curva_liquidacao(pos, L.liquidez_participacao, L.liquidez_horizonte, lq)

    valores = {
        "vol_anual": float(hist["vol_anual"].iloc[-1]),
        "var_ewma_bps": float(hist["var_ewma_bps"].iloc[-1]),
        "net": net_rs / pl,
        "gross": gross_rs / pl,
        "drawdown": float(hist["drawdown"].iloc[-1]),
        "liquidez_dias_max": float(dias.max()) if dias.size else 0.0,
        "liquidez_pct": float(curva["pct"][-1]),
    }
    gatilho = perfil.drawdown_gatilho_stop
    em_stop = gatilho is not None and valores["drawdown"] >= gatilho
    lim = limites_vigentes(perfil, em_stop)
    linhas = []
    for met, (desc, campo_lo, campo_hi) in METRICAS.items():
        lo = lim.get(campo_lo) if campo_lo else None
        hi = lim.get(campo_hi) if campo_hi else None
        if met == "liquidez_pct":
            desc = f"% da carteira liquidável em {L.liquidez_horizonte} pregões"
        linhas.append({"fundo": fundo, "perfil": perfil_nome, "data_ref": data_ref.strftime("%Y-%m-%d"),
                       "modo": "stop" if em_stop else "normal", "metrica": met, "descricao": desc,
                       "valor": valores[met], "limite_min": lo, "limite_max": hi,
                       "status": classificar(valores[met], lo, hi)})
    hist = hist.reset_index().rename(columns={"index": "data"}).assign(fundo=fundo).tail(L.dias_historico)
    return pd.DataFrame(linhas), hist


def avaliar(cfg: Config, nav: pd.DataFrame, expo: pd.DataFrame, carteira: pd.DataFrame
            ) -> tuple[pd.DataFrame, pd.DataFrame]:
    status, hist = [], []
    for fundo in cfg.limites.fundos:
        s, h = avaliar_fundo(fundo, cfg, nav, expo, carteira)
        status.append(s)
        hist.append(h)
        modo = s["modo"].iloc[0]
        rompidos = s.loc[s["status"] == "ROMPIDO", "metrica"].tolist()
        log.info("limites %s (%s, modo %s): %s", fundo, s["perfil"].iloc[0], modo,
                 ", ".join(rompidos) if rompidos else "todos dentro")
    return pd.concat(status, ignore_index=True), pd.concat(hist, ignore_index=True)


def rompimentos(status: pd.DataFrame) -> list[dict]:
    """Linhas ROMPIDO no formato que a máquina de estados consome."""
    out = []
    for r in status[status["status"] == "ROMPIDO"].itertuples(index=False):
        out.append({"fundo": r.fundo, "metrica": r.metrica, "descricao": r.descricao, "valor": float(r.valor),
                    "limite_min": None if pd.isna(r.limite_min) else float(r.limite_min),
                    "limite_max": None if pd.isna(r.limite_max) else float(r.limite_max),
                    "modo": r.modo, "data_ref": r.data_ref})
    return out
