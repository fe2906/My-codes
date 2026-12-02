"""Superfície de volatilidade em (prazo em DU, delta da call): geração sintética, interpolação e gráfico.

A grade em delta é a forma em que a B3 publicava a superfície de vol de ações (e a que o script R
original lia). Aqui a superfície é SINTÉTICA, de forma paramétrica simples:

    vol(T, Δ) = atm(T) + inclinacao(T)·(Δ - 0,5) + curvatura·(Δ - 0,5)²
    atm(T)    = vol_longa + (vol_curta - vol_longa)·e^{-T/tau}
    inclinacao(T) = inclinacao_1a / √max(T, 1/12)

Δ é o delta da call (0,10 = call fora do dinheiro, 0,90 = call dentro do dinheiro, ou seja, put fora
do dinheiro). Inclinação positiva em delta de call = vol maior nos strikes baixos (skew de ações).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.interpolate import RegularGridInterpolator
from scipy.special import ndtr

DUS_PADRAO = (21, 42, 63, 126, 189, 252, 378, 504)
DELTAS_PADRAO = (0.10, 0.25, 0.35, 0.50, 0.65, 0.75, 0.90)


def superficie_sintetica(dus=DUS_PADRAO, deltas=DELTAS_PADRAO, vol_curta=0.34, vol_longa=0.27, tau=0.75,
                         inclinacao_1a=0.06, curvatura=0.10) -> pd.DataFrame:
    """Superfície sintética em formato longo: colunas ``du``, ``delta``, ``vol``."""
    du, delta = np.meshgrid(np.asarray(dus, dtype=float), np.asarray(deltas, dtype=float), indexing="ij")
    T = du / 252.0
    atm = vol_longa + (vol_curta - vol_longa) * np.exp(-T / tau)
    inclinacao = inclinacao_1a / np.sqrt(np.maximum(T, 1.0 / 12.0))
    vol = atm + inclinacao * (delta - 0.5) + curvatura * (delta - 0.5) ** 2
    return pd.DataFrame({"du": du.ravel().astype(int), "delta": delta.ravel(), "vol": np.round(vol.ravel(), 6)})


class SuperficieVol:
    """Superfície em grade completa (todo par prazo x delta presente), interpolada bilinearmente.

    Fora da grade a vol é mantida constante (sem extrapolar inclinação).
    """

    def __init__(self, dados: pd.DataFrame):
        faltam = {"du", "delta", "vol"} - set(dados.columns)
        if faltam:
            raise ValueError(f"colunas ausentes na superfície: {sorted(faltam)}")
        grade = dados.pivot_table(index="du", columns="delta", values="vol", aggfunc="mean").sort_index()
        grade = grade.sort_index(axis=1)
        if grade.isna().any().any():
            raise ValueError("a superfície precisa ter todos os pares (du, delta)")
        if (grade.values <= 0).any():
            raise ValueError("vol não positiva na superfície")
        self.dus = grade.index.to_numpy(dtype=float)
        self.deltas = grade.columns.to_numpy(dtype=float)
        self.matriz = grade.to_numpy(dtype=float)  # linhas = du, colunas = delta
        self._interp = RegularGridInterpolator((self.dus, self.deltas), self.matriz, method="linear")

    def vol(self, du, delta):
        du_c = np.clip(np.asarray(du, dtype=float), self.dus[0], self.dus[-1])
        de_c = np.clip(np.asarray(delta, dtype=float), self.deltas[0], self.deltas[-1])
        du_b, de_b = np.broadcast_arrays(du_c, de_c)
        r = self._interp(np.column_stack([du_b.ravel(), de_b.ravel()])).reshape(du_b.shape)
        return float(r) if r.ndim == 0 else r

    def vol_por_strike(self, S, K, du, r, q=0.0, tol=1e-10, max_iter=100) -> float:
        """Vol para um strike: ponto fixo σ = vol(DU, Δ(σ)), com Δ = N(d1) (delta forward da call).

        É preciso iterar porque o delta depende da própria vol.
        """
        T = du / 252.0
        sigma = self.vol(du, 0.5)
        for _ in range(max_iter):
            d1 = (np.log(S / K) + (r - q + 0.5 * sigma**2) * T) / (sigma * np.sqrt(T))
            novo = self.vol(du, float(ndtr(d1)))
            if abs(novo - sigma) < tol:
                return novo
            sigma = novo
        raise RuntimeError("ponto fixo da vol por strike não convergiu")


def figura_superficie(sup: SuperficieVol, titulo: str = "Superfície de volatilidade (sintética)"):
    """Gráfico 3D interativo (Plotly) da superfície: x = delta, y = DU, z = vol."""
    import plotly.graph_objects as go

    escala_azul = [[0.0, "#cde2fb"], [0.25, "#86b6ef"], [0.5, "#3987e5"], [0.75, "#1c5cab"], [1.0, "#0d366b"]]
    fig = go.Figure(go.Surface(
        x=sup.deltas, y=sup.dus, z=sup.matriz * 100, colorscale=escala_azul,
        colorbar=dict(title="vol (%)"),
        contours=dict(z=dict(show=True, usecolormap=True, project=dict(z=True))),
        hovertemplate="delta %{x:.2f}<br>%{y:.0f} DU<br>vol %{z:.2f}%<extra></extra>",
    ))
    fig.update_layout(
        title=titulo, height=560, margin=dict(l=0, r=0, t=50, b=0),
        scene=dict(xaxis_title="delta da call", yaxis_title="prazo (DU)", zaxis_title="vol (% a.a.)",
                   camera=dict(eye=dict(x=1.6, y=-1.6, z=0.8))),
    )
    return fig
