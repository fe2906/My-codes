"""Gráficos (Plotly) e relatório HTML consolidado."""
from __future__ import annotations

import html
import logging
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

log = logging.getLogger(__name__)

CORES_BENCH = {"IBOV": "grey", "S&P 500": "orange", "CDI": "firebrick"}


def grafico_performance(carteira: pd.DataFrame, precos: pd.DataFrame, posicoes: pd.DataFrame,
                        benchmarks: list[str], regimes: pd.Series | None = None, titulo: str = "") -> go.Figure:
    """Retorno acumulado da carteira (base 1) vs benchmarks, com marcadores de rebalanceamento e regimes."""
    fig = go.Figure()
    if carteira.empty:
        return fig.update_layout(title="Sem dados da carteira")
    acum = (1 + carteira["retorno"]).cumprod()
    acum = acum / acum.iloc[0]
    fig.add_trace(go.Scatter(x=acum.index, y=acum, mode="lines", name="Estratégia", line=dict(color="royalblue", width=2)))

    # marcadores com a composição de cada carteira
    if not posicoes.empty:
        comp = posicoes.groupby("data_fim")["ticker"].apply(list)
        comp = comp[comp.index.isin(acum.index)]
        textos = [f"<b>{d.date()}</b><br>{len(t)} ativos: " + ", ".join(t[:6]) + (" ..." if len(t) > 6 else "")
                  for d, t in comp.items()]
        fig.add_trace(go.Scatter(x=comp.index, y=acum.reindex(comp.index), mode="markers", name="Carteira",
                                 marker=dict(color="crimson", size=5), text=textos, hoverinfo="text"))

    inicio = carteira["data_rebalance"].min()
    for b in benchmarks:
        if b not in precos.columns:
            continue
        s = precos.loc[precos.index >= inicio, b].dropna()
        if s.empty or s.iloc[0] == 0:
            continue
        fig.add_trace(go.Scatter(x=s.index, y=s / s.iloc[0], mode="lines", name=b,
                                 line=dict(dash="dot", width=1.5, color=CORES_BENCH.get(b))))

    if regimes is not None and not regimes.empty:
        r = regimes.reindex(acum.index, method="ffill").bfill()
        blocos = r.ne(r.shift()).cumsum()
        for _, bloco in r.groupby(blocos):
            cor = "rgba(0,160,0,0.10)" if bloco.iloc[0] == 1 else "rgba(200,0,0,0.10)"
            fig.add_vrect(x0=bloco.index.min(), x1=bloco.index.max(), fillcolor=cor, layer="below", line_width=0)

    fig.update_layout(title=titulo or "Retorno acumulado: estratégia vs benchmarks (base 1)", yaxis_type="log",
                      hovermode="x unified", template="plotly_white", legend=dict(x=0.01, y=0.99),
                      margin=dict(l=50, r=30, t=60, b=40))
    return fig


def grafico_rolling(rolling: pd.DataFrame, janela: int) -> go.Figure:
    fig = go.Figure()
    if rolling.empty:
        return fig.update_layout(title="Histórico insuficiente para métricas móveis")
    fig.add_trace(go.Scatter(x=rolling.index, y=rolling["sharpe"], name="Sharpe"))
    fig.add_trace(go.Scatter(x=rolling.index, y=rolling["vol"], name="Vol anual", yaxis="y2"))
    fig.add_trace(go.Scatter(x=rolling.index, y=rolling["drawdown_max"], name="Drawdown máx.", yaxis="y2"))
    fig.add_trace(go.Scatter(x=rolling.index, y=rolling["beta"], name="Beta vs IBOV", line=dict(dash="dot")))
    return fig.update_layout(title=f"Métricas móveis ({janela} períodos)", template="plotly_white",
                             hovermode="x unified", yaxis=dict(title="Sharpe / Beta"),
                             yaxis2=dict(title="Vol / Drawdown", overlaying="y", side="right", tickformat=".0%"))


def histograma(retornos: pd.Series, horizonte: int) -> go.Figure:
    fig = px.histogram(retornos.dropna(), nbins=50, title=f"Distribuição dos retornos por período ({horizonte} dias úteis)")
    return fig.update_layout(template="plotly_white", showlegend=False, xaxis_tickformat=".1%",
                             xaxis_title="retorno do período", yaxis_title="frequência")


def grafico_acerto(acerto: pd.DataFrame, janela: int = 60) -> go.Figure:
    fig = go.Figure()
    if acerto.empty:
        return fig.update_layout(title="Sem períodos investidos")
    movel = acerto["acertou"].rolling(janela, min_periods=janela // 2).mean()
    fig.add_trace(go.Scatter(x=movel.index, y=movel, name="% de períodos positivos (móvel)", line=dict(color="purple")))
    fig.add_hline(y=0.5, line_dash="dash", line_color="grey")
    return fig.update_layout(title=f"Taxa de acerto da carteira (móvel, {janela} períodos)", template="plotly_white",
                             yaxis_tickformat=".0%")


def heatmap_correlacao(precos: pd.DataFrame, caminho: Path) -> None:
    corr = precos.ffill().pct_change(fill_method=None).corr()
    fig = px.imshow(corr, text_auto=".2f", aspect="auto", color_continuous_scale="RdBu_r", zmin=-1, zmax=1,
                    title="Correlação dos retornos diários")
    fig.update_layout(template="plotly_white", height=max(600, 22 * len(corr)))
    fig.write_html(caminho, include_plotlyjs="cdn")


def _tabela(d: dict[str, Any]) -> str:
    def fmt(k: str, v: Any) -> str:
        if isinstance(v, float):
            if any(s in k for s in ("Sharpe", "AUC", "Beta")):
                return f"{v:.2f}"
            if k in {"Períodos", "Previsões avaliadas"}:
                return f"{v:,.0f}".replace(",", ".")
            return f"{v:.2%}"
        return html.escape(str(v))
    linhas = "".join(f"<tr><td>{html.escape(str(k))}</td><td>{fmt(k, v)}</td></tr>" for k, v in d.items())
    return f"<table>{linhas}</table>" if linhas else "<p>n/d</p>"


def salvar_relatorio(caminho: Path, secoes: list[tuple[str, go.Figure | dict | str]], titulo: str) -> None:
    """Escreve um HTML único: cada seção é (título, figura Plotly | dict de métricas | HTML pronto)."""
    partes, primeira_fig = [], True
    for nome, conteudo in secoes:
        partes.append(f"<h2>{html.escape(nome)}</h2>")
        if isinstance(conteudo, go.Figure):
            partes.append(conteudo.to_html(full_html=False, include_plotlyjs="cdn" if primeira_fig else False))
            primeira_fig = False
        elif isinstance(conteudo, dict):
            partes.append(_tabela(conteudo))
        else:
            partes.append(conteudo)
    estilo = ("body{font-family:Segoe UI,Arial,sans-serif;max-width:1200px;margin:24px auto;padding:0 16px;color:#222}"
              "table{border-collapse:collapse;min-width:420px}td{border:1px solid #ddd;padding:6px 10px}"
              "td:first-child{background:#f6f7f9}h2{margin-top:32px;border-bottom:1px solid #eee;padding-bottom:4px}")
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(f"<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'><title>{html.escape(titulo)}</title>"
                       f"<style>{estilo}</style></head><body><h1>{html.escape(titulo)}</h1>{''.join(partes)}</body></html>",
                       encoding="utf-8")
    log.info("relatório salvo em %s", caminho)
