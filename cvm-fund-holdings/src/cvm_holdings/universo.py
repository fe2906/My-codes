"""Universo de análise: os maiores fundos de ações (FIA) em funcionamento, pelo patrimônio líquido.

Fontes (cadastro CVM 175): `registro_classe.csv` (classificação, situação, PL), `registro_fundo.csv` (gestor e
administrador) e, opcionalmente, o cadastro antigo `cad_fi.csv` para completar gestor/administrador.
O PL usado no ranking é o mais recente de cada fundo nos arquivos `cda_fi_PL_*.csv`; sem ele, o do cadastro.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from .config import Config
from .util import ler_csv_cvm, normalizar_cnpj

log = logging.getLogger(__name__)

COLUNAS = ["CNPJ_norm", "Nome", "Anbima", "PL", "DT_PL", "GESTOR", "ADMIN"]


def carregar_registro_classe(pasta_csv: Path) -> pd.DataFrame:
    caminho = pasta_csv / "registro_classe.csv"
    if not caminho.exists():
        raise FileNotFoundError(f"{caminho.name} ausente: rode a etapa 'download' antes")
    df = ler_csv_cvm(caminho, {"ID_Registro_Fundo", "CNPJ_Classe", "Denominacao_Social", "Situacao",
                               "Classificacao", "Classificacao_Anbima", "Patrimonio_Liquido"})
    df["CNPJ_norm"] = df["CNPJ_Classe"].map(normalizar_cnpj)
    df["Patrimonio_Liquido"] = pd.to_numeric(df["Patrimonio_Liquido"], errors="coerce")
    return df


def carregar_registro_fundo(pasta_csv: Path) -> pd.DataFrame | None:
    """Gestor e administrador por ID_Registro_Fundo (sem CPF/CNPJ do gestor: dado pessoal quando é pessoa física)."""
    caminho = pasta_csv / "registro_fundo.csv"
    if not caminho.exists():
        return None
    df = ler_csv_cvm(caminho, {"ID_Registro_Fundo", "Gestor", "Administrador"})
    return df.drop_duplicates("ID_Registro_Fundo").rename(columns={"Gestor": "GESTOR", "Administrador": "ADMIN"})


def carregar_cadastro_legado(pasta_csv: Path) -> pd.DataFrame | None:
    caminho = pasta_csv / "cad_fi.csv"
    if not caminho.exists():
        return None
    df = ler_csv_cvm(caminho, {"CNPJ_FUNDO", "GESTOR", "ADMIN"})
    if "CNPJ_FUNDO" not in df.columns:
        return None
    df["CNPJ_norm"] = df["CNPJ_FUNDO"].map(normalizar_cnpj)
    return (df.dropna(subset=["GESTOR"]).groupby("CNPJ_norm", as_index=False)
              .agg(GESTOR_legado=("GESTOR", "first"), ADMIN_legado=("ADMIN", "first")))


def pl_mais_recente(arquivos_pl: list[Path]) -> pd.DataFrame:
    """PL mais recente de cada fundo em todos os `cda_fi_PL_*.csv` (o último mês costuma estar incompleto)."""
    frames = []
    for fp in arquivos_pl:
        df = ler_csv_cvm(fp, {"CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO", "DT_COMPTC", "VL_PATRIM_LIQ"})
        col = "CNPJ_FUNDO_CLASSE" if "CNPJ_FUNDO_CLASSE" in df.columns else "CNPJ_FUNDO"
        frames.append(pd.DataFrame({
            "CNPJ_norm": df[col].map(normalizar_cnpj),
            "DT_PL": pd.to_datetime(df["DT_COMPTC"], errors="coerce"),
            "PL_cda": pd.to_numeric(df["VL_PATRIM_LIQ"], errors="coerce"),
        }))
    if not frames:
        return pd.DataFrame(columns=["CNPJ_norm", "DT_PL", "PL_cda"])
    pl = pd.concat(frames, ignore_index=True).dropna(subset=["DT_PL", "PL_cda"])
    return pl.sort_values(["CNPJ_norm", "DT_PL"]).drop_duplicates("CNPJ_norm", keep="last")


def construir_universo(cfg: Config) -> pd.DataFrame:
    pasta = cfg.pasta_csv
    u = cfg.universo
    reg = carregar_registro_classe(pasta)
    fia = reg[(reg["Classificacao"].fillna("").str.strip() == u.classificacao)
              & (reg["Situacao"].fillna("").str.strip() == u.situacao)]
    fia = fia[fia["CNPJ_norm"] != ""].drop_duplicates("CNPJ_norm")
    log.info("FIA em funcionamento no cadastro: %d", len(fia))

    pl = pl_mais_recente(sorted(pasta.glob("cda_fi_PL_*.csv")))
    df = fia.merge(pl, on="CNPJ_norm", how="left")
    df["PL"] = df["PL_cda"].fillna(df["Patrimonio_Liquido"])

    if u.cnpjs:
        alvo = {normalizar_cnpj(c) for c in u.cnpjs}
        df = df[df["CNPJ_norm"].isin(alvo)]
        faltando = alvo - set(df["CNPJ_norm"])
        if faltando:
            log.warning("CNPJs pedidos que não são FIA em funcionamento no cadastro: %s", sorted(faltando))
    else:
        df = df.dropna(subset=["PL"]).sort_values("PL", ascending=False).head(u.top_n)

    df = df.rename(columns={"Denominacao_Social": "Nome", "Classificacao_Anbima": "Anbima"})

    rf = carregar_registro_fundo(pasta)
    if rf is not None:
        df = df.merge(rf, on="ID_Registro_Fundo", how="left")
    else:
        df["GESTOR"], df["ADMIN"] = pd.NA, pd.NA

    legado = carregar_cadastro_legado(pasta) if cfg.cvm.cadastro_legado else None
    if legado is not None:
        df = df.merge(legado, on="CNPJ_norm", how="left")
        df["GESTOR"] = df["GESTOR"].fillna(df["GESTOR_legado"])
        df["ADMIN"] = df["ADMIN"].fillna(df["ADMIN_legado"])

    universo = (df.drop_duplicates("CNPJ_norm").sort_values("PL", ascending=False)
                  .reindex(columns=COLUNAS).reset_index(drop=True))
    log.info("Universo: %d fundos, PL total R$ %.2f bi", len(universo), universo["PL"].sum() / 1e9)
    return universo
