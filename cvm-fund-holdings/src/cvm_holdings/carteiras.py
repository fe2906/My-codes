"""Carteiras divulgadas na CDA, consolidadas por fundo, com "look-through" de FIC para os fundos investidos.

Blocos usados da CDA:
  - BLC_4: ações, units e BDRs negociados na B3;
  - BLC_7: investimento no exterior (filtrado para ações e DRs);
  - BLC_2: cotas de outros fundos (as arestas FIC -> fundo investido);
  - PL:    patrimônio líquido mensal de cada fundo (escala do look-through);
  - CONFID: posições sob sigilo temporário (não entram na carteira; vão para o relatório).

Look-through: se o fundo F tem R$ V em cotas do fundo M (PL_M) e M tem R$ x na ação A, a exposição de F à
ação A via M é V / PL_M * x. Posições diretas e indiretas se somam; desce até `profundidade_fic` níveis.
"""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from .config import CarteirasCfg
from .util import coluna_cnpj, eh_ticker_b3, eh_ticker_exterior, ler_csv_cvm, normalizar_cnpj, \
    normalizar_ticker_exterior

log = logging.getLogger(__name__)

COLUNAS_POSICAO = ["CNPJ_norm", "DT_COMPTC", "CD_ATIVO", "DS_ATIVO", "QT_POS_FINAL", "VL_MERC_POS_FINAL", "origem"]


def arquivos_bloco(pasta_csv: Path, bloco: str) -> list[Path]:
    return sorted(pasta_csv.glob(f"cda_fi_{bloco}_*.csv"))


def _base(df: pd.DataFrame) -> pd.DataFrame | None:
    col = coluna_cnpj(df)
    if df.empty or col is None:
        return None
    df = df.copy()
    df["CNPJ_norm"] = df[col].map(normalizar_cnpj)
    df["DT_COMPTC"] = pd.to_datetime(df["DT_COMPTC"], errors="coerce")
    for c in ("QT_POS_FINAL", "VL_MERC_POS_FINAL"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def _concat(frames: list[pd.DataFrame], colunas: list[str]) -> pd.DataFrame:
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=colunas)


def carregar_blc4(arquivos: list[Path], cfg: CarteirasCfg) -> pd.DataFrame:
    """Ações/units/BDRs da B3. `tipos_aplicacao_b3` são prefixos de TP_APLIC (sem diferenciar maiúsculas)."""
    prefixos = tuple(t.strip().lower() for t in cfg.tipos_aplicacao_b3)
    cols = {"CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO", "DT_COMPTC", "TP_APLIC", "CD_ATIVO", "DS_ATIVO",
            "QT_POS_FINAL", "VL_MERC_POS_FINAL"}
    frames = []
    for fp in arquivos:
        df = _base(ler_csv_cvm(fp, cols))
        if df is None or "TP_APLIC" not in df.columns:
            continue
        df = df[df["TP_APLIC"].fillna("").str.strip().str.lower().str.startswith(prefixos)]
        df = df.assign(CD_ATIVO=df["CD_ATIVO"].fillna("").str.strip().str.upper(), origem="BLC_4")
        frames.append(df[COLUNAS_POSICAO])
    return _concat(frames, COLUNAS_POSICAO)


def carregar_blc7(arquivos: list[Path], cfg: CarteirasCfg) -> pd.DataFrame:
    """Ações e DRs no exterior; o código vira "SÍMBOLO PAÍS" (ver util.normalizar_ticker_exterior)."""
    tipos = set(cfg.tipos_ativo_exterior)
    cols = {"CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO", "DT_COMPTC", "TP_ATIVO", "CD_ATIVO_BV_MERC", "CD_PAIS",
            "EMISSOR", "QT_POS_FINAL", "VL_MERC_POS_FINAL"}
    frames = []
    for fp in arquivos:
        df = _base(ler_csv_cvm(fp, cols))
        if df is None or "TP_ATIVO" not in df.columns:
            continue
        df = df[df["TP_ATIVO"].fillna("").str.strip().isin(tipos)]
        if df.empty:
            continue
        pais = df["CD_PAIS"] if "CD_PAIS" in df.columns else pd.Series(None, index=df.index)
        codigo = [normalizar_ticker_exterior(c, p, cfg.paises_exterior, cfg.equivalencias_bolsa)
                  for c, p in zip(df["CD_ATIVO_BV_MERC"], pais)]
        df = df.assign(CD_ATIVO=codigo, DS_ATIVO=df.get("EMISSOR"), origem="BLC_7")
        frames.append(df[df["CD_ATIVO"] != ""][COLUNAS_POSICAO])
    return _concat(frames, COLUNAS_POSICAO)


def carregar_blc2(arquivos: list[Path]) -> pd.DataFrame:
    """Arestas FIC: fundo -> fundo investido (CNPJ_sub), com o valor da posição em cotas."""
    cols = {"CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO", "DT_COMPTC", "CNPJ_FUNDO_CLASSE_COTA", "CNPJ_FUNDO_COTAS",
            "NM_FUNDO_CLASSE_SUBCLASSE_COTA", "DENOM_FUNDO_COTAS", "VL_MERC_POS_FINAL"}
    saida_cols = ["CNPJ_norm", "DT_COMPTC", "CNPJ_sub", "NM_sub", "VL_MERC_POS_FINAL"]
    frames = []
    for fp in arquivos:
        df = _base(ler_csv_cvm(fp, cols))
        if df is None:
            continue
        if "CNPJ_FUNDO_CLASSE_COTA" in df.columns:
            df["CNPJ_sub"] = df["CNPJ_FUNDO_CLASSE_COTA"].map(normalizar_cnpj)
            df["NM_sub"] = df.get("NM_FUNDO_CLASSE_SUBCLASSE_COTA")
        elif "CNPJ_FUNDO_COTAS" in df.columns:
            df["CNPJ_sub"] = df["CNPJ_FUNDO_COTAS"].map(normalizar_cnpj)
            df["NM_sub"] = df.get("DENOM_FUNDO_COTAS")
        else:
            continue
        frames.append(df[saida_cols])
    out = _concat(frames, saida_cols)
    return out[(out["CNPJ_sub"] != "") & (out["VL_MERC_POS_FINAL"] > 0)]


def carregar_pl(arquivos: list[Path]) -> pd.DataFrame:
    cols = {"CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO", "DT_COMPTC", "VL_PATRIM_LIQ"}
    frames = []
    for fp in arquivos:
        df = _base(ler_csv_cvm(fp, cols))
        if df is None:
            continue
        df["VL_PATRIM_LIQ"] = pd.to_numeric(df["VL_PATRIM_LIQ"], errors="coerce")
        frames.append(df[["CNPJ_norm", "DT_COMPTC", "VL_PATRIM_LIQ"]])
    return _concat(frames, ["CNPJ_norm", "DT_COMPTC", "VL_PATRIM_LIQ"]).dropna()


def carregar_confid(arquivos: list[Path]) -> pd.DataFrame:
    cols = {"CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO", "DT_COMPTC", "TP_APLIC", "VL_MERC_POS_FINAL", "DT_CONFID_APLIC"}
    saida_cols = ["CNPJ_norm", "DT_COMPTC", "TP_APLIC", "VL_MERC_POS_FINAL", "DT_CONFID_APLIC"]
    frames = []
    for fp in arquivos:
        df = _base(ler_csv_cvm(fp, cols))
        if df is None:
            continue
        df["DT_CONFID_APLIC"] = pd.to_datetime(df.get("DT_CONFID_APLIC"), errors="coerce")
        frames.append(df.reindex(columns=saida_cols))
    return _concat(frames, saida_cols)


def _alcancaveis(alvos: set[str], arestas: pd.DataFrame, profundidade: int) -> set[str]:
    """Fundos alcançáveis a partir dos alvos descendo até `profundidade` níveis de FIC."""
    vistos, fronteira = set(alvos), set(alvos)
    for _ in range(profundidade):
        prox = set(arestas.loc[arestas["CNPJ_norm"].isin(fronteira), "CNPJ_sub"]) - vistos
        if not prox:
            break
        vistos |= prox
        fronteira = prox
    return vistos


def resolver_fic(diretas: pd.DataFrame, arestas: pd.DataFrame, pl: pd.DataFrame,
                 alvos: set[str], profundidade: int = 3) -> pd.DataFrame:
    """Carteira de cada fundo-alvo, somando posições diretas e indiretas (via cotas de outros fundos).

    Devolve uma linha por (fundo, data, ativo) com valor em R$ da exposição do fundo, `origem` (bloco e nível
    de FIC) e `detentores` (CNPJs dos fundos que detêm a ação diretamente; usado para evitar dupla contagem).
    """
    rede = _alcancaveis(alvos, arestas, profundidade)
    diretas = diretas[diretas["CNPJ_norm"].isin(rede)]
    arestas = arestas[arestas["CNPJ_norm"].isin(rede)]

    dir_idx = {k: g[["CD_ATIVO", "DS_ATIVO", "QT_POS_FINAL", "VL_MERC_POS_FINAL", "origem"]].to_numpy()
               for k, g in diretas.groupby(["CNPJ_norm", "DT_COMPTC"], sort=False)}
    are_idx = {k: g[["CNPJ_sub", "VL_MERC_POS_FINAL"]].to_numpy()
               for k, g in arestas.groupby(["CNPJ_norm", "DT_COMPTC"], sort=False)}
    pl_idx = pl.drop_duplicates(["CNPJ_norm", "DT_COMPTC"], keep="last") \
               .set_index(["CNPJ_norm", "DT_COMPTC"])["VL_PATRIM_LIQ"].to_dict()

    def denominador(cnpj, dt) -> float:
        """PL do fundo investido; sem PL na CDA, aproxima pelo total aplicado (ações + cotas)."""
        v = pl_idx.get((cnpj, dt))
        if v and v > 0:
            return float(v)
        tot = sum(float(r[3]) for r in dir_idx.get((cnpj, dt), []) if r[3] == r[3])
        tot += sum(float(r[1]) for r in are_idx.get((cnpj, dt), []))
        return tot

    def expandir(cnpj, dt, fator, caminho):
        linhas = []
        for cd, ds, qt, vl, origem in dir_idx.get((cnpj, dt), []):
            sufixo = f"_via_{len(caminho)}FIC" if caminho else ""
            linhas.append((cd, ds, qt * fator, vl * fator, origem + sufixo, cnpj))
        if len(caminho) >= profundidade:
            return linhas
        for sub, vl_cota in are_idx.get((cnpj, dt), []):
            if sub == cnpj or sub in caminho:
                continue                      # ciclo
            den = denominador(sub, dt)
            if den <= 0:
                continue
            linhas.extend(expandir(sub, dt, fator * float(vl_cota) / den, caminho + (cnpj,)))
        return linhas

    registros = []
    for cnpj in alvos:
        datas = {d for (c, d) in dir_idx if c == cnpj} | {d for (c, d) in are_idx if c == cnpj}
        for dt in sorted(datas):
            for cd, ds, qt, vl, origem, detentor in expandir(cnpj, dt, 1.0, ()):
                registros.append((cnpj, dt, cd, ds, qt, vl, origem, detentor))

    cols = ["CNPJ_norm", "DT_COMPTC", "CD_ATIVO", "DS_ATIVO", "QT_POS_FINAL", "VL_MERC_POS_FINAL",
            "origem", "detentores"]
    if not registros:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(registros, columns=cols)
    juntar = lambda s: "+".join(sorted(set(s)))  # noqa: E731
    return df.groupby(["CNPJ_norm", "DT_COMPTC", "CD_ATIVO"], as_index=False, sort=True).agg(
        DS_ATIVO=("DS_ATIVO", "first"), QT_POS_FINAL=("QT_POS_FINAL", "sum"),
        VL_MERC_POS_FINAL=("VL_MERC_POS_FINAL", "sum"), origem=("origem", juntar),
        detentores=("detentores", juntar))[cols]


def filtrar_ativos(carteira: pd.DataFrame) -> pd.DataFrame:
    """Mantém códigos B3 válidos e ações do exterior normalizadas, com valor positivo."""
    cd = carteira["CD_ATIVO"].fillna("").astype(str).str.strip().str.upper()
    exterior = carteira["origem"].fillna("").str.contains("BLC_7")
    ok = cd.map(eh_ticker_b3) | (exterior & cd.map(eh_ticker_exterior))
    out = carteira.assign(CD_ATIVO=cd)[ok]
    return out[out["VL_MERC_POS_FINAL"].notna() & (out["VL_MERC_POS_FINAL"] > 0)].reset_index(drop=True)


def consolidar(pasta_csv: Path, cfg: CarteirasCfg, universo: set[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Carrega os blocos, resolve FICs e devolve (carteiras do universo, posições sob sigilo do universo)."""
    blc4 = carregar_blc4(arquivos_bloco(pasta_csv, "BLC_4"), cfg)
    blc7 = carregar_blc7(arquivos_bloco(pasta_csv, "BLC_7"), cfg)
    log.info("BLC_4: %d posições em %d fundos; BLC_7: %d posições em %d fundos",
             len(blc4), blc4["CNPJ_norm"].nunique(), len(blc7), blc7["CNPJ_norm"].nunique())
    diretas = pd.concat([d for d in (blc4, blc7) if not d.empty] or [blc4], ignore_index=True)
    diretas = diretas[diretas["VL_MERC_POS_FINAL"].notna() & (diretas["VL_MERC_POS_FINAL"] > 0)
                      & (diretas["CD_ATIVO"] != "")]

    arestas = carregar_blc2(arquivos_bloco(pasta_csv, "BLC_2"))
    pl = carregar_pl(arquivos_bloco(pasta_csv, "PL"))
    log.info("BLC_2: %d posições em cotas de fundos; PL: %d registros", len(arestas), len(pl))

    carteiras = filtrar_ativos(resolver_fic(diretas, arestas, pl, universo, cfg.profundidade_fic))
    log.info("Carteiras consolidadas: %d linhas, %d fundos, %d datas",
             len(carteiras), carteiras["CNPJ_norm"].nunique(), carteiras["DT_COMPTC"].nunique())

    confid = carregar_confid(arquivos_bloco(pasta_csv, "CONFID"))
    confid = confid[confid["CNPJ_norm"].isin(universo)].reset_index(drop=True)
    if not confid.empty:
        log.info("Posições sob sigilo (CONFID): %d linhas em %d fundos", len(confid), confid["CNPJ_norm"].nunique())
    return carteiras, confid
