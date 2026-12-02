"""Paridade R x Python: as mesmas métricas, calculadas por duas implementações independentes.

Compara, linha a linha, as saídas do núcleo R (outputs/r) com o espelho Python
(outputs/python): resumo de mercado, contribuições por ativo, resumo e curva de liquidez
e simulação de AUM. Uma diferença acima da tolerância indica bug em um dos lados.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

# arquivo -> colunas-chave (o resto, se numérico e presente nos dois lados, é comparado)
ARQUIVOS = {
    "risco_resumo.csv": ["carteira", "metrica"],
    "risco_componentes.csv": ["carteira", "ativo"],
    "liquidez_resumo.csv": ["carteira", "metrica"],
    "liquidez_curva.csv": ["carteira", "dia"],
    "liquidez_aum.csv": ["aum"],
    "liquidez_posicoes.csv": ["carteira", "ativo"],
    "piores_dias.csv": ["carteira", "posicao"],
}


def _longo(df: pd.DataFrame, chaves: list[str]) -> pd.DataFrame:
    num = [c for c in df.columns if c not in chaves and pd.api.types.is_numeric_dtype(df[c])]
    df = df.copy()
    for c in chaves:  # 2.5e+08 (R) e 250000000 (Python) são a mesma chave
        if pd.api.types.is_numeric_dtype(df[c]):
            df[c] = df[c].map(lambda v: f"{float(v):.12g}")
    lg = df.melt(id_vars=chaves, value_vars=num, var_name="coluna", value_name="__v__")
    lg["chave"] = lg[chaves].astype(str).agg("|".join, axis=1)
    return lg[["chave", "coluna", "__v__"]].rename(columns={"__v__": "valor"})


def comparar(pasta_r: Path, pasta_py: Path, tolerancia: float) -> pd.DataFrame:
    """Uma linha por (arquivo, chave, coluna) com valor R, valor Python e diferença."""
    partes = []
    for arq, chaves in ARQUIVOS.items():
        fr, fp = Path(pasta_r) / arq, Path(pasta_py) / arq
        if not fr.exists() or not fp.exists():
            log.warning("paridade: %s ausente em um dos lados", arq)
            continue
        r = _longo(pd.read_csv(fr), chaves)
        p = _longo(pd.read_csv(fp), chaves)
        m = r.merge(p, on=["chave", "coluna"], how="outer", suffixes=("_r", "_py"), indicator=True)
        m.insert(0, "arquivo", arq)
        partes.append(m)
    if not partes:
        raise FileNotFoundError("nenhum arquivo para comparar (rode o núcleo R e o espelho Python)")
    df = pd.concat(partes, ignore_index=True)
    vr, vp = df["valor_r"].astype(float), df["valor_py"].astype(float)
    ambos_inf = np.isinf(vr) & np.isinf(vp) & (np.sign(vr) == np.sign(vp))
    ambos_nan = vr.isna() & vp.isna() & (df["_merge"] == "both")
    df["dif_abs"] = (vr - vp).abs().where(~ambos_inf, 0.0)
    escala = np.maximum(1.0, np.maximum(vr.abs(), vp.abs()))
    df["dif_rel"] = (df["dif_abs"] / escala).where(~ambos_inf, 0.0)
    df["ok"] = ((df["dif_rel"] <= tolerancia) | ambos_inf | ambos_nan) & (df["_merge"] == "both")
    df = df.rename(columns={"_merge": "presente_em"})
    df["presente_em"] = df["presente_em"].map({"both": "ambos", "left_only": "so_R", "right_only": "so_Python"})
    return df


def resumo(df: pd.DataFrame) -> pd.DataFrame:
    """Por arquivo: quantos valores comparados, quantos batem e a maior diferença relativa."""
    return (df.groupby("arquivo")
              .agg(valores=("ok", "size"), batem=("ok", "sum"), maior_dif_rel=("dif_rel", "max"))
              .reset_index())
