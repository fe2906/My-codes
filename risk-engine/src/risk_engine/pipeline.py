"""Orquestração das etapas: dados -> núcleo R -> espelho Python -> cauda -> limites -> resgates
-> paridade -> relatório. Cada etapa lê da config e grava em outputs/."""
from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import pandas as pd

from . import cauda, dados, dados_sinteticos, limites, liquidez, mercado, nucleo_r, paridade, relatorio, resgates
from . import rompimentos as rmp
from .config import Config

log = logging.getLogger(__name__)


def _gravar(df: pd.DataFrame, caminho: Path) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(caminho, index=False, float_format="%.15g")
    log.info("gravado %s/%s (%d linhas)", caminho.parent.name, caminho.name, len(df))


def pasta_r(cfg: Config) -> Path:
    return cfg.pasta_saida / "r"


def pasta_py(cfg: Config) -> Path:
    return cfg.pasta_saida / "python"


# ---------------------------------------------------------------------------
def garantir_dados(cfg: Config, forcar: bool = False) -> None:
    arquivos = [cfg.dados.retornos, cfg.dados.carteira, cfg.dados.nav, cfg.dados.exposicoes, cfg.dados.movimentacoes]
    if forcar or not all(cfg.entrada(a).exists() for a in arquivos):
        log.info("gerando dados sintéticos (seed %d)", cfg.sinteticos.seed)
        dados_sinteticos.salvar(cfg, dados_sinteticos.gerar_tudo(cfg))


def retornos_preparados(cfg: Config) -> tuple[pd.DataFrame, pd.DataFrame]:
    ret, cart = dados.ler_retornos(cfg), dados.ler_carteira(cfg)
    dados.conferir_series(ret, cart, cfg.mercado.carteiras)
    return dados.preparar_retornos(ret, cfg.dados.tratamento_faltantes, cfg.dados.serie_proxy), cart


def etapa_nucleo_r(cfg: Config, obrigatorio: bool = True) -> Path | None:
    if nucleo_r.localizar_rscript() is None and not obrigatorio:
        log.warning("Rscript não encontrado: seguindo só com o espelho Python (sem paridade)")
        return None
    return nucleo_r.rodar_nucleo(nucleo_r.RAIZ_PROJETO, cfg.arquivo, pasta_r(cfg))


def etapa_espelho(cfg: Config) -> Path:
    """Mesmas métricas do núcleo R, calculadas em Python (validação e fallback)."""
    R, cart = retornos_preparados(cfg)
    out = pasta_py(cfg)
    for nome, df in mercado.calcular(R, cart, cfg.mercado).items():
        _gravar(df, out / f"{nome}.csv")
    pl = dados.pl_atual(dados.ler_nav(cfg))
    for nome, df in liquidez.calcular(cart, pl, cfg.liquidez).items():
        _gravar(df, out / f"{nome}.csv")
    return out


def etapa_cauda(cfg: Config) -> dict[str, pd.DataFrame]:
    R, cart = retornos_preparados(cfg)
    res = {"cauda_comparativo": cauda.comparar_metodos(R, cart, cfg.mercado, cfg.cauda),
           "cauda_contribuicao": cauda.contribuicao_cauda(R, cart, cfg.mercado, cfg.cauda)}
    for nome, df in res.items():
        _gravar(df, cfg.pasta_saida / f"{nome}.csv")
    return res


def etapa_limites(cfg: Config, hoje: date | None = None) -> dict:
    nav, expo, cart = dados.ler_nav(cfg), dados.ler_exposicoes(cfg), dados.ler_carteira(cfg)
    status, hist = limites.avaliar(cfg, nav, expo, cart)
    _gravar(status, cfg.pasta_saida / "limites_status.csv")
    _gravar(hist, cfg.pasta_saida / "limites_historico.csv")
    hoje = hoje or pd.Timestamp(status["data_ref"].max()).date()
    arq_estado = cfg.caminho(cfg.limites.arquivo_estado)
    estado = rmp.carregar(arq_estado)
    mudancas = rmp.atualizar(estado, limites.rompimentos(status), hoje)
    log.info("rompimentos: %d novos, %d mantidos, %d resolvidos, %d com prazo vencido",
             len(mudancas["novos"]), len(mudancas["mantidos"]), len(mudancas["resolvidos"]), len(mudancas["vencidos"]))
    pend = rmp.pendencias(estado, hoje)
    texto = rmp.texto_pendencias(pend, cfg.limites.aprovacao, hoje, len(estado["ativos"]))
    arq_pend = cfg.pasta_saida / f"pendencias_{hoje.isoformat()}.txt"
    arq_pend.write_text(texto, encoding="utf-8")
    rmp.registrar_notificacao(estado, [e["id"] for e in pend], hoje)
    rmp.salvar(estado, arq_estado)
    for linha in texto.strip().splitlines():
        log.info("  %s", linha)
    return {"status": status, "historico": hist, "estado": estado}


def etapa_resgates(cfg: Config, usar_r: bool | None = None) -> dict[str, pd.DataFrame]:
    mov, nav = dados.ler_movimentacoes(cfg), dados.ler_nav(cfg)
    arq_curva = pasta_r(cfg) / "liquidez_curva.csv"
    if usar_r is False or not arq_curva.exists():
        arq_curva = pasta_py(cfg) / "liquidez_curva.csv"
    res = resgates.calcular(mov, nav, pd.read_csv(arq_curva), cfg.resgates)
    for nome, df in res.items():
        _gravar(df, cfg.pasta_saida / f"{nome}.csv")
    return res


def etapa_paridade(cfg: Config) -> tuple[pd.DataFrame, pd.DataFrame, bool]:
    df = paridade.comparar(pasta_r(cfg), pasta_py(cfg), cfg.paridade.tolerancia)
    _gravar(df, cfg.pasta_saida / "paridade.csv")
    res = paridade.resumo(df)
    _gravar(res, cfg.pasta_saida / "paridade_resumo.csv")
    ok = bool(df["ok"].all())
    falhas = df[~df["ok"]]
    if ok:
        log.info("paridade R x Python: %d valores comparados, todos dentro da tolerância (maior dif. relativa %.1e)",
                 len(df), df["dif_rel"].max())
    else:
        log.error("paridade R x Python: %d de %d valores divergem. Exemplos:\n%s", len(falhas), len(df),
                  falhas.head(10).to_string())
    return df, res, ok


def tabela_estado(estado: dict) -> pd.DataFrame:
    linhas = [{"id": e["id"], "status": e["status"], "detectado_em": e["detectado_em"],
               "justificado_por": e.get("justificado_por") or "-",
               "reenquadramento": e.get("data_reenquadramento") or "-",
               "aprovacoes": ", ".join(e.get("aprovacoes", [])) or "-", "avisos": e.get("notificacoes", 0)}
              for e in estado["ativos"].values()]
    return pd.DataFrame(linhas)


def etapa_relatorio(cfg: Config, usar_r: bool | None = None) -> Path:
    """usar_r=None: usa as saídas do núcleo R se existirem, senão as do espelho Python."""
    out = cfg.pasta_saida
    if usar_r is None:
        usar_r = (pasta_r(cfg) / "risco_resumo.csv").exists()
    fonte = pasta_r(cfg) if usar_r else pasta_py(cfg)
    ler = lambda p: pd.read_csv(p) if p.exists() else None  # noqa: E731
    d: dict = {"fonte_mercado": "núcleo R" if fonte == pasta_r(cfg) else "espelho Python (R indisponível)"}
    for nome in ("risco_resumo", "risco_componentes", "piores_dias", "liquidez_curva", "liquidez_resumo",
                 "liquidez_posicoes", "liquidez_aum"):
        d[nome] = pd.read_csv(fonte / f"{nome}.csv")
    for nome in ("cauda_comparativo", "cauda_contribuicao", "limites_status", "resgates_permanencia",
                 "resgates_vertices", "resgates_cobertura", "paridade_resumo"):
        df = ler(out / f"{nome}.csv")
        if df is not None:
            d[nome] = df
    h = ler(out / "limites_historico.csv")
    if h is not None:
        d["limites_historico"] = h.assign(data=pd.to_datetime(h["data"]))
    arq_estado = cfg.caminho(cfg.limites.arquivo_estado)
    if arq_estado.exists():
        d["estado_rompimentos"] = tabela_estado(rmp.carregar(arq_estado))
    return relatorio.montar(out, d, cfg, out / cfg.relatorio.arquivo)


def tudo(cfg: Config, sem_r: bool = False, refazer_dados: bool = False) -> bool:
    """Roda o pipeline completo. Devolve False se a paridade falhar."""
    garantir_dados(cfg, refazer_dados)
    tem_r = False
    if not sem_r:
        tem_r = etapa_nucleo_r(cfg, obrigatorio=False) is not None
    etapa_espelho(cfg)
    etapa_cauda(cfg)
    etapa_limites(cfg)
    etapa_resgates(cfg, usar_r=tem_r)
    ok = True
    if tem_r:
        _, _, ok = etapa_paridade(cfg)
    else:
        for f in ("paridade.csv", "paridade_resumo.csv"):
            (cfg.pasta_saida / f).unlink(missing_ok=True)
    etapa_relatorio(cfg, usar_r=tem_r)
    return ok
