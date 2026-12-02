"""Risco de liquidez em Python: espelho do núcleo R (R/risco_liquidez.R).

Usado pela paridade, pelo controle de limites (dias para zerar, % liquidável) e pela
cobertura de resgates. Hipótese: por dia negocia-se `participacao` x ADV de cada ação;
ETF de índice, futuros e câmbio são liquidados no 1o dia.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import LiquidezCfg
from .rotulos import rotulo_participacao


def posicoes_carteira(carteira: pd.DataFrame, nome: str, consolidado: list[str] | None = None) -> pd.DataFrame:
    """Posições de uma carteira com `quantidade_vendida`. No CONSOLIDADO as quantidades dos fundos
    entram em módulo (um fundo comprado e outro vendido no mesmo papel disputam o mesmo volume)."""
    if nome != "CONSOLIDADO":
        p = carteira[carteira["carteira"] == nome].copy()
        if p.empty:
            raise ValueError(f"carteira '{nome}' não encontrada")
        p["quantidade_vendida"] = np.maximum(-p["quantidade"], 0.0)
        return p.reset_index(drop=True)
    p = carteira[carteira["carteira"].isin(consolidado or [])].copy()
    if p.empty:
        raise ValueError(f"nenhum fundo do consolidado encontrado: {consolidado}")
    p["q_abs"] = p["quantidade"].abs()
    p["qv"] = np.maximum(-p["quantidade"], 0.0)
    p["n_abs"] = p["notional"].abs()
    soma = p.groupby("ativo")[["q_abs", "qv", "n_abs"]].sum()
    base = p.drop_duplicates("ativo").set_index("ativo").loc[soma.index].reset_index()
    base["carteira"] = "CONSOLIDADO"
    base["quantidade"] = soma["q_abs"].to_numpy()
    base["quantidade_vendida"] = soma["qv"].to_numpy()
    base["notional"] = soma["n_abs"].to_numpy()
    return base.drop(columns=["q_abs", "qv", "n_abs"])


def dias_para_zerar(q: np.ndarray, adv: np.ndarray, part: float) -> np.ndarray:
    q, adv = np.asarray(q, dtype=float), np.asarray(adv, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        d = np.abs(q) / (part * adv)
    d[np.isnan(adv) | (adv <= 0)] = np.inf
    return d


def _liquidaveis(pos: pd.DataFrame, lq: LiquidezCfg) -> pd.DataFrame:
    return pos[pos["classe"].isin(lq.classes_acoes + lq.classes_liquidez_imediata)].reset_index(drop=True)


def _pct_short_interest(pos: pd.DataFrame) -> np.ndarray:
    qv = pos["quantidade_vendida"].to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(qv > 0, qv / pos["short_interest"].to_numpy(dtype=float), np.nan)


def curva_liquidacao(pos: pd.DataFrame, part: float, horizonte: int, lq: LiquidezCfg) -> dict:
    """Fração de cada posição liquidada em 1..H pregões e % da carteira (bruta) liquidada."""
    pos = _liquidaveis(pos, lq)
    q_abs = pos["quantidade"].abs().to_numpy(dtype=float)
    not_abs = pos["notional"].abs().to_numpy(dtype=float)
    vol_dia = part * pos["adv_30d"].to_numpy(dtype=float)
    vol_dia[np.isnan(vol_dia) | (vol_dia < 0)] = 0.0
    acum = np.outer(vol_dia, np.arange(1, horizonte + 1))
    with np.errstate(divide="ignore", invalid="ignore"):
        frac = np.minimum(acum, q_abs[:, None]) / q_abs[:, None]
    frac[q_abs == 0, :] = 1.0
    frac[pos["classe"].isin(lq.classes_liquidez_imediata).to_numpy(), :] = 1.0
    notional_liq = (frac * not_abs[:, None]).sum(axis=0)
    return {"frac": pd.DataFrame(frac, index=pos["ativo"], columns=range(1, horizonte + 1)),
            "notional_liq": notional_liq, "pct": notional_liq / not_abs.sum(), "total": not_abs.sum()}


def tabela_liquidez(pos: pd.DataFrame, lq: LiquidezCfg) -> pd.DataFrame:
    pos = _liquidaveis(pos, lq)
    out = pos[["ativo", "classe", "quantidade", "notional", "adv_30d"]].copy()
    e_acao = pos["classe"].isin(lq.classes_acoes).to_numpy()
    for p in lq.participacoes_adv:
        d = dias_para_zerar(pos["quantidade"], pos["adv_30d"], p)
        d[~e_acao] = 1.0
        out[f"dias_{rotulo_participacao(p)}"] = d
    with np.errstate(divide="ignore", invalid="ignore"):
        out["pct_free_float"] = np.where(e_acao, pos["quantidade"].abs() / pos["free_float"], np.nan)
    out["pct_short_interest"] = np.where(e_acao, _pct_short_interest(pos), np.nan)
    return out


def resumo_liquidez(pos: pd.DataFrame, lq: LiquidezCfg) -> dict[str, float]:
    acoes = pos[pos["classe"].isin(lq.classes_acoes)]
    res: dict[str, float] = {}
    for p in lq.participacoes_adv:
        d = dias_para_zerar(acoes["quantidade"], acoes["adv_30d"], p)
        res[f"dias_max_{rotulo_participacao(p)}"] = float(d.max()) if d.size else 0.0
    d_curva = dias_para_zerar(acoes["quantidade"], acoes["adv_30d"], lq.participacao_curva)
    pesos = acoes["notional"].abs().to_numpy(dtype=float)
    res["dias_medio_pond"] = float((pesos * d_curva).sum() / pesos.sum()) if pesos.sum() > 0 else 0.0
    curva = curva_liquidacao(pos, lq.participacao_curva, max(lq.horizontes_resumo), lq)
    for h in lq.horizontes_resumo:
        res[f"pct_liq_{h}d"] = float(curva["pct"][h - 1])
    with np.errstate(divide="ignore", invalid="ignore"):
        ff = (acoes["quantidade"].abs() / acoes["free_float"]).to_numpy(dtype=float)
    si = _pct_short_interest(acoes)
    res["pct_free_float_max"] = float(ff[np.isfinite(ff)].max()) if np.isfinite(ff).any() else 0.0
    res["pct_short_interest_max"] = float(si[np.isfinite(si)].max()) if np.isfinite(si).any() else 0.0
    return res


def simular_aum(pos: pd.DataFrame, pl_base: float, grade: list[float], lq: LiquidezCfg) -> pd.DataFrame:
    """Escala as posições por AUM / PL da própria carteira escalada (um tamanho por linha)."""
    if not np.isfinite(pl_base) or pl_base <= 0:
        raise ValueError("PL base inválido para a simulação de AUM")
    if len(set(grade)) != len(grade):
        raise ValueError("grade de AUM com tamanhos repetidos")
    linhas = []
    for aum in grade:
        f = aum / pl_base
        p = pos.copy()
        for col in ("quantidade", "quantidade_vendida", "notional"):
            p[col] = p[col] * f
        linhas.append({"aum": aum, "fator": f, **resumo_liquidez(p, lq)})
    return pd.DataFrame(linhas)


def calcular(carteira: pd.DataFrame, pl: dict[str, float], lq: LiquidezCfg) -> dict[str, pd.DataFrame]:
    tab, curvas, resumos = [], [], []
    for nome in lq.carteiras:
        pos = posicoes_carteira(carteira, nome, lq.consolidado)
        t = tabela_liquidez(pos, lq)
        tab.append(t.assign(carteira=nome)[["carteira", *t.columns]])
        cv = curva_liquidacao(pos, lq.participacao_curva, lq.horizonte_max, lq)
        curvas.append(pd.DataFrame({"carteira": nome, "dia": np.arange(1, lq.horizonte_max + 1),
                                    "pct_liquidado": cv["pct"], "notional_liquidado": cv["notional_liq"]}))
        rl = resumo_liquidez(pos, lq)
        resumos.append(pd.DataFrame({"carteira": nome, "metrica": list(rl), "valor": list(rl.values())}))
    pl_base = float(sum(pl[f] for f in lq.consolidado))
    aum = simular_aum(posicoes_carteira(carteira, "CONSOLIDADO", lq.consolidado), pl_base, lq.grade_aum, lq)
    aum.insert(0, "pl_base", pl_base)
    return {"liquidez_posicoes": pd.concat(tab, ignore_index=True),
            "liquidez_curva": pd.concat(curvas, ignore_index=True),
            "liquidez_resumo": pd.concat(resumos, ignore_index=True),
            "liquidez_aum": aum}
