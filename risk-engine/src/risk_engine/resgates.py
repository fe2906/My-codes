"""Matriz de probabilidade de resgate (estilo ANBIMA) e cobertura de liquidez.

Três peças, todas sobre fluxos sintéticos de cotistas:

1. Permanência (FIFO por cotas): cada resgate consome os lotes de aplicação mais antigos
   do mesmo cotista. Resgates parciais e aportes múltiplos são casados corretamente, e um
   resgate no mesmo dia da aplicação tem permanência 0 (entra na primeira faixa).
   A distribuição por faixa é dada por número de pedaços casados e por valor.
2. Matriz por vértice (1, 2, 3, 4, 5, 21, 42, 63 dias úteis): para cada janela de h pregões,
   resgates brutos da janela / PL do dia anterior ao início. Resume com média, quantil e máximo.
3. Cobertura: % da carteira liquidável em h pregões (curva de liquidez) / resgate esperado
   em h pregões (quantil da matriz). Abaixo de 1, a carteira não cobre o resgate esperado.
"""
from __future__ import annotations

import logging
from collections import deque

import numpy as np
import pandas as pd

from .config import ResgatesCfg

log = logging.getLogger(__name__)
EPS = 1e-9


def pares_fifo(mov: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """Casa resgates com aplicações (FIFO por cotas). Devolve (pedaços casados, cotas sem lastro)."""
    ordem = mov.assign(_o=(mov["tipo"] == "RESGATE").astype(int)).sort_values(["cotista", "data", "_o"])
    pedacos, sem_lastro = [], 0.0
    for cotista, g in ordem.groupby("cotista", sort=False):
        lotes: deque[list] = deque()   # [data_aplicacao, cotas_restantes]
        for r in g.itertuples(index=False):
            if r.tipo == "APLICACAO":
                lotes.append([r.data, float(r.cotas)])
                continue
            restante, valor_por_cota = float(r.cotas), float(r.valor) / float(r.cotas)
            while restante > EPS and lotes:
                lote = lotes[0]
                usado = min(restante, lote[1])
                pedacos.append({"cotista": cotista, "data_aplicacao": lote[0], "data_resgate": r.data,
                                "dias": (r.data - lote[0]).days, "cotas": usado, "valor": usado * valor_por_cota})
                lote[1] -= usado
                restante -= usado
                if lote[1] <= EPS:
                    lotes.popleft()
            if restante > EPS + 1e-9 * float(r.cotas):   # ignora resíduo de ponto flutuante
                sem_lastro += restante
    if sem_lastro > 0:
        log.warning("resgates sem aplicação correspondente: %.2f cotas (ignoradas)", sem_lastro)
    return pd.DataFrame(pedacos), sem_lastro


def rotulos_faixas(faixas: list[int]) -> list[str]:
    rot = [f"{faixas[0]}-{faixas[1]}d"] + [f"{a + 1}-{b}d" for a, b in zip(faixas[1:-1], faixas[2:])]
    return rot + [f">{faixas[-1]}d"]


def distribuicao_permanencia(pares: pd.DataFrame, faixas: list[int]) -> pd.DataFrame:
    """Probabilidade de resgate por faixa de permanência, por número e por valor.
    include_lowest=True: permanência 0 (resgate no mesmo dia) entra na primeira faixa."""
    bins = [*faixas, np.inf]
    rot = rotulos_faixas(faixas)
    fx = pd.cut(pares["dias"], bins=bins, labels=rot, right=True, include_lowest=True)
    if fx.isna().any():
        raise ValueError("permanência fora das faixas (negativa?)")
    tab = pares.assign(faixa=fx).groupby("faixa", observed=False).agg(n=("dias", "size"), valor=("valor", "sum"))
    tab["prob_numero"] = tab["n"] / tab["n"].sum()
    tab["prob_valor"] = tab["valor"] / tab["valor"].sum()
    return tab.reset_index()


def matriz_vertices(mov: pd.DataFrame, nav_fundo: pd.DataFrame, vertices: list[int], quantil: float) -> pd.DataFrame:
    """Resgate bruto acumulado em h pregões como % do PL do dia anterior à janela."""
    pl = nav_fundo.set_index("data")["pl"].sort_index()
    resg = mov[mov["tipo"] == "RESGATE"].groupby("data")["valor"].sum()
    resg = resg.reindex(pl.index, fill_value=0.0)
    linhas = []
    for h in vertices:
        pct = (resg.rolling(h).sum() / pl.shift(h)).dropna()
        linhas.append({"vertice_du": h, "n_janelas": len(pct), "media": pct.mean(),
                       f"q{quantil * 100:g}": pct.quantile(quantil), "maximo": pct.max()})
    return pd.DataFrame(linhas)


def cobertura(matriz: pd.DataFrame, curva_pct: pd.Series, quantil: float) -> pd.DataFrame:
    """Índice de liquidez por vértice = % liquidável em h pregões / resgate esperado (quantil)."""
    col = f"q{quantil * 100:g}"
    out = matriz[["vertice_du", col]].rename(columns={col: "resgate_esperado"}).copy()
    out["liquidez_disponivel"] = curva_pct.reindex(out["vertice_du"]).to_numpy()
    with np.errstate(divide="ignore"):
        out["indice_liquidez"] = out["liquidez_disponivel"] / out["resgate_esperado"]
    out["cobre"] = out["indice_liquidez"] >= 1
    return out


def calcular(mov: pd.DataFrame, nav: pd.DataFrame, curva: pd.DataFrame, cfg: ResgatesCfg) -> dict[str, pd.DataFrame]:
    m = mov[mov["fundo"] == cfg.fundo]
    if m.empty:
        raise ValueError(f"sem movimentações para {cfg.fundo}")
    pares, sem_lastro = pares_fifo(m)
    dist = distribuicao_permanencia(pares, cfg.faixas_dias)
    matriz = matriz_vertices(m, nav[nav["carteira"] == cfg.fundo], cfg.vertices_du, cfg.quantil_resgate)
    c = curva[curva["carteira"] == cfg.fundo].set_index("dia")["pct_liquidado"]
    cob = cobertura(matriz, c, cfg.quantil_resgate)
    log.info("resgates %s: %d pedaços FIFO, permanência mediana %.0f dias; vértices sem cobertura: %s",
             cfg.fundo, len(pares), pares["dias"].median(),
             ", ".join(str(v) for v in cob.loc[~cob["cobre"], "vertice_du"]) or "nenhum")
    return {"resgates_permanencia": dist, "resgates_vertices": matriz, "resgates_cobertura": cob,
            "resgates_pares": pares.assign(fundo=cfg.fundo)}
