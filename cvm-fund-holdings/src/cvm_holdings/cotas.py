"""Cota diária dos fundos (informe diário da CVM).

Desde a Resolução CVM 175 uma classe pode ter várias subclasses (ID_SUBCLASSE), cada uma com a própria cota
(taxas diferentes, valores iniciais diferentes). Misturar subclasses na mesma série cria saltos de cota que não
são retorno. Aqui cada fundo fica com UMA série: a subclasse com mais observações (desempate: maior PL médio).
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from .util import coluna_cnpj, ler_csv_cvm, normalizar_cnpj

log = logging.getLogger(__name__)

COLUNAS = ["CNPJ_norm", "ID_SUBCLASSE", "DT_COMPTC", "VL_QUOTA", "VL_PATRIM_LIQ"]


def ler_informes(arquivos: list[Path], cnpjs: set[str]) -> pd.DataFrame:
    cols = {"CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO", "ID_SUBCLASSE", "DT_COMPTC", "VL_QUOTA", "VL_PATRIM_LIQ"}
    frames = []
    for fp in arquivos:
        df = ler_csv_cvm(fp, cols)
        col = coluna_cnpj(df)
        if col is None:
            log.warning("sem coluna de CNPJ: %s", fp.name)
            continue
        df["CNPJ_norm"] = df[col].map(normalizar_cnpj)
        df = df[df["CNPJ_norm"].isin(cnpjs)]
        if df.empty:
            continue
        frames.append(pd.DataFrame({
            "CNPJ_norm": df["CNPJ_norm"],
            "ID_SUBCLASSE": df["ID_SUBCLASSE"].fillna("").str.strip() if "ID_SUBCLASSE" in df else "",
            "DT_COMPTC": pd.to_datetime(df["DT_COMPTC"], errors="coerce"),
            "VL_QUOTA": pd.to_numeric(df["VL_QUOTA"], errors="coerce"),
            "VL_PATRIM_LIQ": pd.to_numeric(df.get("VL_PATRIM_LIQ"), errors="coerce"),
        }))
    if not frames:
        return pd.DataFrame(columns=COLUNAS)
    out = pd.concat(frames, ignore_index=True).dropna(subset=["DT_COMPTC", "VL_QUOTA"])
    return out[out["VL_QUOTA"] > 0]


def escolher_subclasse(informes: pd.DataFrame) -> pd.DataFrame:
    """Uma série de cota por fundo, sempre da mesma subclasse (ver docstring do módulo)."""
    if informes.empty:
        return informes.reindex(columns=COLUNAS)
    resumo = (informes.groupby(["CNPJ_norm", "ID_SUBCLASSE"], as_index=False)
                      .agg(n=("VL_QUOTA", "size"), pl=("VL_PATRIM_LIQ", "mean")))
    resumo["pl"] = resumo["pl"].fillna(0.0)
    escolhida = (resumo.sort_values(["CNPJ_norm", "n", "pl", "ID_SUBCLASSE"], ascending=[True, False, False, True])
                       .drop_duplicates("CNPJ_norm"))
    multiplas = resumo["CNPJ_norm"].value_counts()
    n_mult = int((multiplas > 1).sum())
    if n_mult:
        log.info("%d fundo(s) com mais de uma subclasse no informe diário: usada uma série por fundo", n_mult)
    out = informes.merge(escolhida[["CNPJ_norm", "ID_SUBCLASSE"]], on=["CNPJ_norm", "ID_SUBCLASSE"])
    out = out.sort_values(["CNPJ_norm", "DT_COMPTC"], kind="stable")
    return out.drop_duplicates(["CNPJ_norm", "DT_COMPTC"], keep="last").reset_index(drop=True)[COLUNAS]


def carregar_cotas(pasta_csv: Path, cnpjs: set[str]) -> pd.DataFrame:
    arquivos = sorted(pasta_csv.glob("inf_diario_fi_*.csv"))
    cotas = escolher_subclasse(ler_informes(arquivos, cnpjs))
    log.info("Cotas: %d observações de %d fundos (%d arquivos)", len(cotas), cotas["CNPJ_norm"].nunique(),
             len(arquivos))
    return cotas


def series_por_fundo(cotas: pd.DataFrame) -> dict[str, pd.Series]:
    """{cnpj: série de cota indexada por data}."""
    return {c: g.set_index("DT_COMPTC")["VL_QUOTA"].sort_index() for c, g in cotas.groupby("CNPJ_norm")}
