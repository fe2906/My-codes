"""Relatório HTML único (Plotly) com mercado, cauda, liquidez, limites, resgates e paridade."""
from __future__ import annotations

import html
import logging
from pathlib import Path
from typing import Callable

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

log = logging.getLogger(__name__)

# paleta categórica validada (ordem fixa; ver README) e cores de status (sempre com rótulo)
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
OK, CRITICO, NEUTRO = "#0ca30c", "#d03b3b", "#8a8984"
LAYOUT = dict(template="plotly_white", font=dict(family="Segoe UI, Arial, sans-serif", size=12),
              margin=dict(l=60, r=30, t=50, b=40), hoverlabel=dict(namelength=-1))


# ---------------------------------------------------------------------------
# formatação
# ---------------------------------------------------------------------------
def pct(x, casas: int = 2) -> str:
    return "n/d" if pd.isna(x) else f"{x * 100:.{casas}f}%".replace(".", ",")


def num(x, casas: int = 2) -> str:
    if pd.isna(x):
        return "n/d"
    if x == float("inf"):
        return "∞"
    return f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def tabela(df: pd.DataFrame, formatos: dict[str, Callable] | None = None, classes: dict[str, Callable] | None = None) -> str:
    """DataFrame -> <table>. `formatos`: coluna -> função de formatação; `classes`: coluna -> classe CSS."""
    formatos, classes = formatos or {}, classes or {}
    cab = "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns)
    linhas = []
    for _, r in df.astype(object).iterrows():   # astype(object): inteiros não viram 1.0 na linha
        cels = []
        for c in df.columns:
            v = r[c]
            txt = formatos[c](v) if c in formatos else ("n/d" if pd.isna(v) else str(v))
            texto_livre = c not in formatos and df[c].dtype == object
            cls = f' class="{classes[c](v)}"' if c in classes else (' class="txt"' if texto_livre else "")
            cels.append(f"<td{cls}>{html.escape(txt)}</td>")
        linhas.append("<tr>" + "".join(cels) + "</tr>")
    return f"<div class='tab'><table><thead><tr>{cab}</tr></thead><tbody>{''.join(linhas)}</tbody></table></div>"


def _fig(fig: go.Figure, primeira: list[bool]) -> str:
    out = fig.to_html(full_html=False, include_plotlyjs="cdn" if primeira[0] else False,
                      config={"displaylogo": False, "responsive": True})
    primeira[0] = False
    return out


# ---------------------------------------------------------------------------
# gráficos
# ---------------------------------------------------------------------------
def grafico_contrib_var(comp: pd.DataFrame, carteira: str) -> go.Figure:
    c = comp[comp["carteira"] == carteira].sort_values("var_pct")
    fig = go.Figure(go.Bar(x=c["var_pct"], y=c["ativo"], orientation="h", marker_color=SERIES[0],
                           customdata=c["exposicao"],
                           hovertemplate="%{y}<br>contribuição %{x:.1%}<br>exposição %{customdata:.1%}<extra></extra>"))
    fig.update_layout(**LAYOUT, title=f"{carteira}: contribuição de cada ativo ao VaR paramétrico (Euler)",
                      xaxis_tickformat=".0%", height=max(320, 22 * len(c)), showlegend=False)
    return fig


def grafico_es_metodos(cauda: pd.DataFrame, carteira: str) -> go.Figure:
    c = cauda[cauda["carteira"] == carteira]
    fig = go.Figure()
    for i, (col, nome) in enumerate([("es_gaussiano", "Gaussiano"), ("es_historico", "Histórico"),
                                     ("es_t_student", "t-Student"), ("es_evt_gpd", "EVT (GPD)")]):
        fig.add_trace(go.Bar(x=c["cenario"], y=c[col], name=nome, marker_color=SERIES[i],
                             hovertemplate=f"{nome}<br>%{{x}}: %{{y:.2%}}<extra></extra>"))
    fig.update_layout(**LAYOUT, barmode="group", title=f"{carteira}: Expected Shortfall de 1 dia por método e cenário",
                      yaxis_tickformat=".1%", legend=dict(orientation="h", y=1.08), height=380)
    return fig


def grafico_contrib_cauda(contrib: pd.DataFrame, carteira: str, cenario: str) -> go.Figure:
    c = contrib[(contrib["carteira"] == carteira) & (contrib["cenario"] == cenario)].sort_values("es_hist_pct")
    fig = go.Figure()
    fig.add_trace(go.Bar(x=c["es_gauss_pct"], y=c["ativo"], orientation="h", name="Gaussiano", marker_color=SERIES[0]))
    fig.add_trace(go.Bar(x=c["es_hist_pct"], y=c["ativo"], orientation="h", name="Histórico (dias de cauda)",
                         marker_color=SERIES[1]))
    fig.update_layout(**LAYOUT, barmode="group", xaxis_tickformat=".0%", height=max(340, 30 * len(c)),
                      title=f"{carteira}: participação de cada ativo no ES ({cenario})",
                      legend=dict(orientation="h", y=1.06))
    return fig


def grafico_curva(curva: pd.DataFrame, horizonte: int = 63) -> go.Figure:
    fig = go.Figure()
    for i, (nome, g) in enumerate(curva.groupby("carteira", sort=False)):
        g = g[g["dia"] <= horizonte]
        fig.add_trace(go.Scatter(x=g["dia"], y=g["pct_liquidado"], name=nome, mode="lines",
                                 line=dict(color=SERIES[i], width=2),
                                 hovertemplate=f"{nome}<br>%{{x}} pregões: %{{y:.1%}}<extra></extra>"))
    fig.update_layout(**LAYOUT, title="Curva de liquidação: % da carteira (bruta) zerada em N pregões",
                      xaxis_title="pregões", yaxis_tickformat=".0%", yaxis_range=[0, 1.02], hovermode="x unified",
                      legend=dict(orientation="h", y=1.08), height=380)
    return fig


def grafico_aum(aum: pd.DataFrame, coluna: str, titulo: str, formato: str, cor: str) -> go.Figure:
    fig = go.Figure(go.Scatter(x=aum["aum"] / 1e6, y=aum[coluna], mode="lines+markers", line=dict(color=cor, width=2),
                               marker=dict(size=8), hovertemplate="AUM %{x:,.0f} mi<br>%{y" + formato + "}<extra></extra>"))
    fig.add_vline(x=aum["pl_base"].iloc[0] / 1e6, line_dash="dot", line_color=NEUTRO,
                  annotation_text="PL atual", annotation_position="top")
    fig.update_layout(**LAYOUT, title=titulo, xaxis_title="AUM simulado (R$ milhões)", height=340, showlegend=False,
                      yaxis_tickformat=formato.lstrip(":") if "%" in formato else None)
    return fig


def grafico_limites(hist: pd.DataFrame, status: pd.DataFrame, fundo: str) -> go.Figure:
    h = hist[hist["fundo"] == fundo]
    s = status[status["fundo"] == fundo].set_index("metrica")
    painel = [("vol_anual", "Vol realizada (90d)", ".0%"), ("var_ewma_bps", "VaR EWMA 1 dia (bps)", ".0f"),
              ("drawdown", "Drawdown desde o pico", ".0%"), ("net", "Exposição líquida", ".0%"),
              ("gross", "Exposição bruta", ".0%")]
    fig = make_subplots(rows=len(painel), cols=1, shared_xaxes=True, vertical_spacing=0.04,
                        subplot_titles=[p[1] for p in painel])
    for i, (met, nome, fmt) in enumerate(painel, start=1):
        fig.add_trace(go.Scatter(x=h["data"], y=h[met], mode="lines", line=dict(color=SERIES[0], width=2), name=nome,
                                 hovertemplate=f"{nome}<br>%{{x|%d/%m/%Y}}: %{{y:{fmt}}}<extra></extra>"), row=i, col=1)
        for lado in ("limite_min", "limite_max"):
            v = s.loc[met, lado] if met in s.index else None
            if v is not None and pd.notna(v):
                fig.add_hline(y=v, line_dash="dash", line_color=CRITICO, line_width=1, row=i, col=1,
                              annotation_text=f"limite ({s.loc[met, 'modo']})", annotation_position="top left",
                              annotation_font_size=10)
        fig.update_yaxes(tickformat=fmt, row=i, col=1)
    fig.update_layout(**LAYOUT, height=180 * len(painel), showlegend=False,
                      title=f"{fundo}: métricas diárias e limites vigentes")
    return fig


def grafico_permanencia(dist: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Bar(x=dist["faixa"].astype(str), y=dist["prob_numero"], name="por número de resgates",
                         marker_color=SERIES[0]))
    fig.add_trace(go.Bar(x=dist["faixa"].astype(str), y=dist["prob_valor"], name="por valor resgatado",
                         marker_color=SERIES[1]))
    fig.update_layout(**LAYOUT, barmode="group", yaxis_tickformat=".0%", height=360,
                      title="Distribuição da permanência até o resgate (FIFO por cotas)",
                      legend=dict(orientation="h", y=1.08))
    return fig


# ---------------------------------------------------------------------------
# montagem
# ---------------------------------------------------------------------------
CSS = """
:root{--bg:#fcfcfb;--fg:#1d1d1b;--muted:#5f5e5a;--line:#e4e3df;--head:#f3f2ef;--ok:#e7f5e7;--bad:#fbe6e6}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#1a1a19;--fg:#f0efec;--muted:#b5b4ad;
--line:#3a3a37;--head:#262624;--ok:#1f3a1f;--bad:#4a2323}}
body{background:var(--bg);color:var(--fg);font-family:Segoe UI,Arial,sans-serif;max-width:1180px;margin:24px auto;
padding:0 16px;line-height:1.45}
h1{margin-bottom:4px}h2{margin-top:40px;border-bottom:1px solid var(--line);padding-bottom:4px}
.meta,.nota{color:var(--muted);font-size:13px}.tab{overflow-x:auto;margin:8px 0 18px}
table{border-collapse:collapse;font-size:13px;min-width:420px}
th,td{border:1px solid var(--line);padding:5px 9px;text-align:right;white-space:nowrap}
th{background:var(--head);text-align:center}td:first-child,th:first-child{text-align:left}
td.ok{background:var(--ok)}td.bad{background:var(--bad);font-weight:600}td.txt{text-align:left}
code{background:var(--head);padding:1px 4px;border-radius:3px}
"""


def montar(pasta: Path, dados: dict, cfg, arquivo: Path) -> Path:
    """`dados`: dicionário de DataFrames já calculados (núcleo R ou espelho Python, cauda, limites...)."""
    p = [True]
    partes: list[str] = []
    add = partes.append
    rc = f"{cfg.mercado.confianca_var * 100:g}"
    resumo, comp = dados["risco_resumo"], dados["risco_componentes"]
    fonte = dados.get("fonte_mercado", "núcleo R")

    # ---- mercado
    add("<h2>1. Risco de mercado (carteira atual sobre o histórico)</h2>")
    add(f"<p class='nota'>Fonte: {html.escape(fonte)}. Retornos diários; perdas em % do PL; janela de "
        f"{cfg.mercado.janela_vol} pregões para vol, VaR, TE e betas; EWMA com λ = {cfg.mercado.ewma_lambda}.</p>")
    cen = cfg.mercado.cenarios
    piv = resumo.pivot(index="carteira", columns="metrica", values="valor").reindex(cfg.mercado.carteiras)
    humano = lambda nome: nome.removeprefix("es_").replace("_", " ") + "%"  # noqa: E731  es_1a_95 -> 1a 95%
    cols = {"vol_anual": "Vol anual", f"var_param_{rc}": f"VaR {rc}% 1d", "vol_ewma_anual": "Vol EWMA anual",
            f"var_ewma_{rc}": f"VaR EWMA {rc}% 1d", f"te_anual_{cfg.mercado.benchmark_te}": "Tracking error anual",
            f"es_gauss_{cen[1][0]}": f"ES {humano(cen[1][0])}", f"es_gauss_{cen[-1][0]}": f"Stress {humano(cen[-1][0])}",
            f"beta_{cfg.mercado.benchmarks[0]}": f"Beta {cfg.mercado.benchmarks[0]}"}
    t = piv[list(cols)].rename(columns=cols).reset_index()
    add(tabela(t, {c: (lambda v: num(v, 2)) if c.startswith("Beta") else pct for c in t.columns if c != "carteira"}))
    for c in cfg.cauda.carteiras:
        add(_fig(grafico_contrib_var(comp, c), p))

    # ---- cauda
    if "cauda_comparativo" in dados:
        cauda = dados["cauda_comparativo"]
        add("<h2>2. Cauda: Gaussiano x Histórico x t-Student x EVT</h2>")
        add("<p class='nota'>O ES gaussiano assume caudas finas. A t-Student (MLE) e a EVT (GPD nos excessos acima do "
            "quantil 90% das perdas) estimam a cauda diretamente; a EVT só extrapola quando o quantil pedido está "
            "além do limiar e há excessos suficientes. Histórico com menos de "
            f"{cfg.cauda.min_obs_cauda} observações na cauda é marcado como pouco confiável.</p>")
        for c in cfg.cauda.carteiras:
            add(_fig(grafico_es_metodos(cauda, c), p))
        t = cauda[["carteira", "cenario", "n_obs", "n_cauda", "es_gaussiano", "es_historico", "es_t_student",
                   "t_graus_liberdade", "es_evt_gpd", "evt_xi", "razao_hist_gauss", "historico_confiavel"]]
        add(tabela(t, {"es_gaussiano": pct, "es_historico": pct, "es_t_student": pct, "es_evt_gpd": pct,
                       "t_graus_liberdade": lambda v: num(v, 1), "evt_xi": lambda v: num(v, 2),
                       "razao_hist_gauss": lambda v: num(v, 2), "historico_confiavel": lambda v: "sim" if v else "não"}))
        if "cauda_contribuicao" in dados and not dados["cauda_contribuicao"].empty:
            for c in cfg.cauda.carteiras:
                add(_fig(grafico_contrib_cauda(dados["cauda_contribuicao"], c, cfg.relatorio.cenario_contribuicao_cauda), p))

    # ---- piores dias
    pi = dados["piores_dias"]
    add(f"<h2>3. Piores {cfg.mercado.piores_dias_n} dias da carteira atual (janela de {cfg.mercado.piores_dias_janela} pregões)</h2>")
    for c in cfg.cauda.carteiras:
        t = pi[pi["carteira"] == c].drop(columns="carteira").head(10)
        add(f"<p><b>{html.escape(c)}</b> (10 primeiros)</p>")
        add(tabela(t, {k: pct for k in t.columns if k not in ("posicao", "data")}))

    # ---- liquidez
    add("<h2>4. Risco de liquidez</h2>")
    add(f"<p class='nota'>Negociando {cfg.liquidez.participacao_curva:.0%} do volume médio diário (ADV 30d) por "
        "pregão. ETF de índice, futuros e câmbio contam como liquidados no 1º dia. No consolidado, posições dos "
        "fundos no mesmo papel somam em módulo.</p>")
    add(_fig(grafico_curva(dados["liquidez_curva"]), p))
    ordem = list(dict.fromkeys(dados["liquidez_resumo"]["metrica"]))
    lr = dados["liquidez_resumo"].pivot(index="carteira", columns="metrica", values="valor")
    lr = lr.reindex(index=cfg.liquidez.carteiras, columns=ordem).reset_index()
    add(tabela(lr, {c: (pct if c.startswith("pct") else (lambda v: num(v, 1))) for c in lr.columns if c != "carteira"}))
    pos = dados["liquidez_posicoes"]
    pos = pos[(pos["carteira"] == "CONSOLIDADO") & (pos["classe"].isin(cfg.liquidez.classes_acoes))]
    col_d = [c for c in pos.columns if c.startswith("dias_")]
    t = pos.sort_values(col_d[0], ascending=False).head(8)[["ativo", "quantidade", "notional", *col_d,
                                                              "pct_free_float", "pct_short_interest"]]
    add("<p><b>Consolidado: posições mais demoradas de zerar</b></p>")
    add(tabela(t, {"quantidade": lambda v: num(v, 0), "notional": lambda v: num(v, 0),
                   **{c: (lambda v: num(v, 1)) for c in col_d}, "pct_free_float": pct, "pct_short_interest": pct}))
    aum = dados["liquidez_aum"]
    h5 = 5 if 5 in cfg.liquidez.horizontes_resumo else cfg.liquidez.horizontes_resumo[0]
    add(_fig(grafico_aum(aum, f"pct_liq_{h5}d", f"Simulação de AUM: % da carteira zerada em {h5} pregões", ":.0%",
                         SERIES[0]), p))
    dmax = f"dias_max_{cfg.liquidez.participacao_curva * 100:g}"
    add(_fig(grafico_aum(aum, dmax, "Simulação de AUM: pregões para zerar a posição mais ilíquida", ":.0f",
                         SERIES[1]), p))

    # ---- limites
    if "limites_status" in dados:
        st = dados["limites_status"]
        add("<h2>5. Controle de limites</h2>")
        add(f"<p class='nota'>Data de referência {html.escape(str(st['data_ref'].iloc[0]))}. Limites ilustrativos da "
            "config; em modo stop (drawdown acima do gatilho) valem os limites do bloco <code>stop</code>.</p>")
        t = st[["fundo", "modo", "descricao", "valor", "limite_min", "limite_max", "status"]].copy()
        fmt_v = lambda r: (num(r["valor"], 0) if r["metrica"] == "var_ewma_bps"  # noqa: E731
                           else num(r["valor"], 1) if r["metrica"] == "liquidez_dias_max" else pct(r["valor"], 1))
        t["valor"] = st.apply(fmt_v, axis=1)
        for lado in ("limite_min", "limite_max"):
            t[lado] = st.apply(lambda r: "-" if pd.isna(r[lado]) else (
                num(r[lado], 0) if r["metrica"] in ("var_ewma_bps", "liquidez_dias_max") else pct(r[lado], 0)), axis=1)
        t["status"] = t["status"].map({"OK": "✔ OK", "ROMPIDO": "✖ ROMPIDO"}).fillna(t["status"])
        add(tabela(t, classes={"status": lambda v: "ok" if "OK" in v else ("bad" if "ROMPIDO" in v else "")}))
        for f in st["fundo"].unique():
            add(_fig(grafico_limites(dados["limites_historico"], st, f), p))
        est = dados.get("estado_rompimentos")
        if est is not None and not est.empty:
            add("<p><b>Estado dos rompimentos</b> (máquina de estados: pendente → justificado → aprovado; "
                "resolvido quando o limite volta a ser respeitado)</p>")
            add(tabela(est))

    # ---- resgates
    if "resgates_vertices" in dados:
        add(f"<h2>6. Resgates: matriz de probabilidade (estilo ANBIMA) e cobertura ({html.escape(cfg.resgates.fundo)})</h2>")
        add(_fig(grafico_permanencia(dados["resgates_permanencia"]), p))
        mv = dados["resgates_vertices"]
        add(tabela(mv, {c: pct for c in mv.columns if c not in ("vertice_du", "n_janelas")}))
        cob = dados["resgates_cobertura"]
        add("<p class='nota'>Índice de liquidez = % da carteira liquidável em h pregões ÷ resgate esperado "
            f"(quantil {cfg.resgates.quantil_resgate:.0%} da matriz) em h pregões. Abaixo de 1, não cobre.</p>")
        add(tabela(cob, {"resgate_esperado": pct, "liquidez_disponivel": pct, "indice_liquidez": lambda v: num(v, 1),
                         "cobre": lambda v: "✔ sim" if v else "✖ não"},
                   {"cobre": lambda v: "ok" if v else "bad"}))

    # ---- paridade
    if "paridade_resumo" in dados:
        pr = dados["paridade_resumo"]
        add("<h2>7. Paridade R x Python</h2>")
        add(f"<p class='nota'>Cada valor do núcleo R recalculado por uma implementação Python independente. "
            f"Tolerância relativa {cfg.paridade.tolerancia:g}.</p>")
        add(tabela(pr, {"maior_dif_rel": lambda v: f"{v:.1e}"}))

    corpo = "".join(partes)
    titulo = "risk-engine: relatório de risco"
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(
        f"<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width, initial-scale=1'><title>Relatório de risco</title>"
        f"<style>{CSS}</style></head><body><h1>{titulo}</h1>"
        f"<p class='meta'>Dados 100% sintéticos (gerador com seed {cfg.sinteticos.seed}). Gerado por "
        f"<code>python -m risk_engine tudo</code>.</p>{corpo}</body></html>", encoding="utf-8")
    log.info("relatório salvo em %s/%s", arquivo.parent.name, arquivo.name)
    return arquivo
