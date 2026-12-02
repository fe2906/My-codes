"""Relatório HTML único (abre offline exceto pelas bibliotecas JS em CDN), com 3 abas:
  1) Por fundo: carteira anterior, última divulgada e estimada (Δ), gráfico dos maiores Δ, posições sob sigilo;
  2) Por ativo: fundos que mais aumentaram/reduziram e maiores detentores estimados;
  3) Backtest: métricas agregadas, distribuições, série temporal e ranking de fundos.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from importlib import resources
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Config

log = logging.getLogger(__name__)


def _nativo(v):
    if v is None:
        return None
    if isinstance(v, (pd.Timestamp, datetime)):
        return None if pd.isna(v) else v.strftime("%Y-%m-%d")
    if isinstance(v, (np.floating, float)):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if v is pd.NA or v is pd.NaT:
        return None
    return v


def registros(df: pd.DataFrame | None, colunas: list[str] | None = None) -> list[dict]:
    if df is None or df.empty:
        return []
    if colunas:
        df = df[[c for c in colunas if c in df.columns]]
    return [{k: _nativo(v) for k, v in r.items()} for r in df.to_dict("records")]


def _ler(caminho: Path) -> pd.DataFrame | None:
    return pd.read_parquet(caminho) if caminho.exists() else None


def _resumo_confid(confid: pd.DataFrame | None) -> dict:
    if confid is None or confid.empty:
        return {}
    saida = {}
    ultimas = confid.groupby("CNPJ_norm")["DT_COMPTC"].max()
    for cnpj, dt in ultimas.items():
        sub = confid[(confid["CNPJ_norm"] == cnpj) & (confid["DT_COMPTC"] == dt)]
        cats = sub.groupby("TP_APLIC", as_index=False, dropna=False).agg(
            n=("VL_MERC_POS_FINAL", "size"), valor=("VL_MERC_POS_FINAL", "sum"),
            fim_sigilo=("DT_CONFID_APLIC", "max")).rename(columns={"TP_APLIC": "categoria"})
        saida[cnpj] = {"data": _nativo(dt), "n": int(len(sub)), "total_brl": _nativo(sub["VL_MERC_POS_FINAL"].sum()),
                       "categorias": registros(cats)}
    return saida


def _carteira_divulgada(carteiras: pd.DataFrame, cnpj: str, data) -> pd.DataFrame | None:
    if data is None or pd.isna(data):
        return None
    sub = carteiras[(carteiras["CNPJ_norm"] == cnpj) & (carteiras["DT_COMPTC"] == pd.Timestamp(data))]
    if sub.empty:
        return None
    g = sub.groupby("CD_ATIVO", as_index=False).agg(DS_ATIVO=("DS_ATIVO", "first"), QT_POS_FINAL=("QT_POS_FINAL", "sum"),
                                                    VL_MERC_POS_FINAL=("VL_MERC_POS_FINAL", "sum"),
                                                    origem=("origem", "first"), detentores=("detentores", "first"))
    g["peso"] = g["VL_MERC_POS_FINAL"] / g["VL_MERC_POS_FINAL"].sum()
    return g.sort_values("peso", ascending=False)


def _payload_backtest(bt: pd.DataFrame | None, por_fundo: pd.DataFrame | None, nomes: dict, gestores: dict,
                      cfg: Config) -> dict | None:
    if bt is None or bt.empty:
        return None
    bt = bt.copy()
    bt["data_alvo"] = pd.to_datetime(bt["data_alvo"])
    media = lambda s: _nativo(s.dropna().mean()) if s.notna().any() else None  # noqa: E731
    agg = {
        "n_obs": int(len(bt)), "n_fundos": int(bt["CNPJ_norm"].nunique()),
        "mae_w": media(bt["mae_w"]), "mae_naive": media(bt["mae_naive"]), "ganho": media(bt["ganho_vs_naive"]),
        "pct_vitorias": float((bt["ganho_vs_naive"] > 1e-12).mean()),
        "pct_derrotas": float((bt["ganho_vs_naive"] < -1e-12).mean()),
        "dir_acc": media(bt["dir_acc"]), "cobertura": media(bt["cobertura"]),
        "corr_delta": media(bt["corr_delta"]), "topk_prec": media(bt["topk_prec"]),
        "r2_fit": media(bt["r2_fit"]), "pct_modelo_usado": float(bt["modelo_usado"].mean()),
        "top_k": cfg.backtest.top_k,
    }
    colunas = ["Fundo", "Gestor", "n_observacoes", "mae_w_medio", "mae_naive_medio", "ganho_medio",
               "dir_acc_medio", "cobertura_media", "topk_prec_medio", "r2_fit_medio"]
    ranking, piores = [], []
    if por_fundo is not None and not por_fundo.empty:
        pf = por_fundo.assign(Fundo=por_fundo["CNPJ_norm"].map(nomes), Gestor=por_fundo["CNPJ_norm"].map(gestores))
        pf = pf.sort_values("ganho_medio", ascending=False)
        ranking = registros(pf.head(cfg.relatorio.ranking_melhores), colunas)
        piores = registros(pf.tail(cfg.relatorio.ranking_piores).iloc[::-1], colunas)
    ts = bt.groupby("data_alvo").agg(dir_acc=("dir_acc", "mean"), ganho=("ganho_vs_naive", "mean"),
                                     n=("CNPJ_norm", "count")).reset_index()
    hist = {k: [float(x) for x in bt[c].dropna()] for k, c in
            (("mae_w", "mae_w"), ("ganho", "ganho_vs_naive"), ("dir_acc", "dir_acc"), ("corr_delta", "corr_delta"))}
    return {"agg": agg, "ranking": ranking, "piores": piores, "ts": registros(ts), "hist": hist}


def montar_payload(cfg: Config, universo: pd.DataFrame, carteiras: pd.DataFrame, resumo: pd.DataFrame,
                   estimativas: pd.DataFrame, confid: pd.DataFrame | None = None,
                   bt: pd.DataFrame | None = None, bt_fundo: pd.DataFrame | None = None) -> dict:
    r = cfg.relatorio
    hoje = pd.Timestamp(cfg.hoje())
    nomes = dict(zip(universo["CNPJ_norm"], universo["Nome"].fillna("")))
    gestores = dict(zip(universo["CNPJ_norm"], universo["GESTOR"].fillna("")))
    admins = dict(zip(universo["CNPJ_norm"], universo["ADMIN"].fillna("")))
    pls = dict(zip(universo["CNPJ_norm"], universo["PL"]))
    no_universo = set(universo["CNPJ_norm"])
    confid_resumo = _resumo_confid(confid)

    fundos, movimentos = {}, []
    for linha in resumo.itertuples(index=False):
        cnpj = linha.CNPJ_norm
        atual = _carteira_divulgada(carteiras, cnpj, linha.data_base)
        anterior = _carteira_divulgada(carteiras, cnpj, linha.data_anterior)
        est = estimativas[estimativas["CNPJ_norm"] == cnpj].copy()
        if atual is not None:
            est = est.merge(atual[["CD_ATIVO", "origem", "detentores"]], on="CD_ATIVO", how="left")
        fundos[cnpj] = {
            "nome": nomes.get(cnpj, cnpj), "pl": _nativo(pls.get(cnpj)), "gestor": gestores.get(cnpj, ""),
            "admin": admins.get(cnpj, ""), "data_atual": _nativo(linha.data_base),
            "data_anterior": _nativo(linha.data_anterior),
            "dias_atraso": int((hoje - pd.Timestamp(linha.data_base)).days) if pd.notna(linha.data_base) else None,
            "n_obs_cota": int(linha.n_obs_cota), "r2": _nativo(linha.r2), "alpha": _nativo(linha.alpha),
            "modelo_usado": bool(linha.modelo_usado), "motivo": linha.motivo or "",
            "atual": registros(atual, ["CD_ATIVO", "DS_ATIVO", "QT_POS_FINAL", "VL_MERC_POS_FINAL", "peso", "origem"]),
            "anterior": registros(anterior, ["CD_ATIVO", "DS_ATIVO", "QT_POS_FINAL", "VL_MERC_POS_FINAL", "peso",
                                             "origem"]),
            "estimada": registros(est, ["CD_ATIVO", "w_anterior", "w_estimado", "delta_pp", "origem"]),
            "confid": confid_resumo.get(cnpj),
        }
        for e in est.itertuples(index=False):
            dets = set(str(getattr(e, "detentores", "") or "").split("+")) - {""}
            # posição que o fundo só tem via outro fundo do universo já está contada nesse outro fundo
            ja_contado = bool(dets) and dets <= (no_universo - {cnpj})
            movimentos.append({"CNPJ_norm": cnpj, "Fundo": nomes.get(cnpj, cnpj), "Gestor": gestores.get(cnpj, ""),
                               "CD_ATIVO": e.CD_ATIVO, "w_anterior": e.w_anterior, "w_estimado": e.w_estimado,
                               "delta_pp": e.delta_pp, "valor_estimado_brl": e.w_estimado * linha.valor_base,
                               "delta_brl": e.delta_pp / 100.0 * linha.valor_base, "ja_contado": ja_contado})

    ativos = {}
    mov = pd.DataFrame(movimentos)
    cols_mov = ["Fundo", "Gestor", "w_anterior", "w_estimado", "delta_pp", "delta_brl"]
    if not mov.empty:
        for ticker, g in mov.groupby("CD_ATIVO"):
            g = g.sort_values("delta_pp", ascending=False)
            ativos[ticker] = {
                "aumentos": registros(g[g["delta_pp"] > r.limiar_delta_pp].head(r.max_linhas_ativo), cols_mov),
                "reducoes": registros(g[g["delta_pp"] < -r.limiar_delta_pp].sort_values("delta_pp")
                                      .head(r.max_linhas_ativo), cols_mov),
                "detentores": registros(g.sort_values("valor_estimado_brl", ascending=False).head(r.max_detentores),
                                        ["Fundo", "Gestor", "w_estimado", "valor_estimado_brl"]),
                "n_fundos": int(g["CNPJ_norm"].nunique()),
                "total_brl": float(g.loc[~g["ja_contado"], "valor_estimado_brl"].sum()),
            }

    lista_fundos = sorted(({"cnpj": c, "nome": f["nome"], "gestor": f["gestor"], "pl_mi": (f["pl"] or 0) / 1e6}
                           for c, f in fundos.items()), key=lambda x: -x["pl_mi"])
    por_gestor: dict[str, list[str]] = {}
    for f in lista_fundos:
        if f["gestor"]:
            por_gestor.setdefault(f["gestor"], []).append(f["cnpj"])
    return {
        "titulo": r.titulo,
        "gerado_em": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "data_referencia": hoje.strftime("%Y-%m-%d"),
        "lista_fundos": lista_fundos,
        "lista_ativos": sorted(ativos),
        "gestores": [{"nome": g, "n_fundos": len(v), "cnpjs": v} for g, v in sorted(por_gestor.items())],
        "fundos": fundos,
        "ativos": ativos,
        "backtest": _payload_backtest(bt, bt_fundo, nomes, gestores, cfg),
    }


def renderizar(payload: dict) -> str:
    modelo = resources.files("cvm_holdings").joinpath("templates/relatorio.html").read_text(encoding="utf-8")
    # "</" escapado: um nome com "</script>" não pode fechar o bloco de script
    dados = json.dumps(payload, ensure_ascii=False, default=_nativo).replace("</", "<\\/")
    titulo = (payload["titulo"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return modelo.replace("__TITULO__", titulo).replace("/*__DADOS__*/null", dados)


def gerar_relatorio(cfg: Config) -> Path:
    p = cfg.pasta_processado
    universo, carteiras = _ler(p / "universo.parquet"), _ler(p / "carteiras.parquet")
    resumo, estimativas = _ler(p / "estimativas_resumo.parquet"), _ler(p / "estimativas.parquet")
    if any(x is None for x in (universo, carteiras, resumo, estimativas)):
        raise FileNotFoundError("faltam arquivos intermediários: rode as etapas 'universo', 'dados' e 'estimar'")
    payload = montar_payload(cfg, universo, carteiras, resumo, estimativas, _ler(p / "confid.parquet"),
                             _ler(p / "backtest.parquet"), _ler(p / "backtest_por_fundo.parquet"))
    destino = cfg.pasta_saida / "relatorio.html"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(renderizar(payload), encoding="utf-8")
    log.info("Relatório: %s (%d fundos, %d ativos, backtest=%s)", destino, len(payload["fundos"]),
             len(payload["ativos"]), payload["backtest"] is not None)
    return destino
