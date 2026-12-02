"""Relatório HTML único (Plotly embutido, funciona offline) da demonstração."""
from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

from .superficie import figura_superficie

AZUL, LARANJA, TINTA, TINTA_2, GRADE = "#2a78d6", "#eb6834", "#0b0b0b", "#52514e", "#e6e5e1"


def _num(x, casas=2, pct=False) -> str:
    """Número no formato brasileiro (1.234,56). NaN vira n/d."""
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "n/d"
    v = float(x) * (100 if pct else 1)
    s = f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s + ("%" if pct else "")


def _layout(fig: go.Figure, titulo: str, eixo_x: str, eixo_y: str) -> go.Figure:
    fig.update_layout(
        title=dict(text=titulo, x=0, font=dict(size=15, color=TINTA)), template="simple_white", height=400,
        margin=dict(l=60, r=20, t=50, b=95), hovermode="x unified", font=dict(color=TINTA_2),
        legend=dict(orientation="h", y=-0.28, x=0, xanchor="left", yanchor="top"),
    )
    fig.update_xaxes(title=eixo_x, showgrid=False)
    fig.update_yaxes(title=eixo_y, showgrid=True, gridcolor=GRADE, ticksuffix="%")
    return fig


def figura_curva(rc, tab: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_scatter(x=tab["du"], y=tab["taxa_flat_forward"] * 100, name="flat-forward 252", line=dict(color=AZUL, width=2),
                    hovertemplate="%{y:.3f}%")
    fig.add_scatter(x=tab["du"], y=tab["taxa_spline"] * 100, name="spline cúbica", line=dict(color=LARANJA, width=2, dash="dot"),
                    hovertemplate="%{y:.3f}%")
    fig.add_scatter(x=rc.curva.du, y=rc.curva.taxas * 100, name="vértices", mode="markers",
                    marker=dict(color=TINTA, size=8, line=dict(color="white", width=2)), hovertemplate="%{y:.3f}%")
    return _layout(fig, "Curva pré: taxa à vista", "prazo (dias úteis)", "% a.a. (base 252)")


def figura_termo(tab: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_scatter(x=tab["du"], y=tab["termo21_flat_forward"] * 100, name="flat-forward 252",
                    line=dict(color=AZUL, width=2), hovertemplate="%{y:.3f}%")
    fig.add_scatter(x=tab["du"], y=tab["termo21_spline"] * 100, name="spline cúbica",
                    line=dict(color=LARANJA, width=2, dash="dot"), hovertemplate="%{y:.3f}%")
    return _layout(fig, "Taxa a termo de 21 DU começando em cada prazo", "início do termo (dias úteis)",
                   "% a.a. (base 252)")


def figura_smile(smile: pd.DataFrame, du: int, spot: float) -> go.Figure:
    fig = go.Figure(go.Scatter(x=smile["strike"], y=smile["vol"] * 100, mode="lines+markers", name="vol",
                               line=dict(color=AZUL, width=2), marker=dict(size=8), hovertemplate="%{y:.2f}%"))
    fig.add_vline(x=spot, line=dict(color=TINTA_2, dash="dash", width=1),
                  annotation_text=f"spot {_num(spot)}", annotation_position="top")
    fig.update_layout(showlegend=False)
    return _layout(fig, f"Vol por strike tirada da superfície em delta ({du} DU)", "strike", "vol (% a.a.)")


_NUMERICO = re.compile(r"^[-+]?[\d.,]+%?$|^n/d$")


def _tabela(df: pd.DataFrame) -> str:
    """Tabela HTML: colunas numéricas à direita, colunas de texto à esquerda."""
    texto = [not all(_NUMERICO.match(str(v)) for v in df[c]) for c in df.columns]
    cls = ['class="txt"' if t else "" for t in texto]
    cab = "".join(f"<th {k}>{html.escape(str(c))}</th>" for c, k in zip(df.columns, cls))
    linhas = "".join("<tr>" + "".join(f"<td {k}>{html.escape(str(v))}</td>" for v, k in zip(row, cls)) + "</tr>"
                     for row in df.itertuples(index=False))
    return f'<div class="tabela"><table><thead><tr>{cab}</tr></thead><tbody>{linhas}</tbody></table></div>'


def gerar_relatorio(arquivo: Path, rc, curva_tab, di1, opcoes, sup, smile, feriados, cfg_sup) -> Path:
    figs = [figura_curva(rc, curva_tab), figura_termo(curva_tab), figura_superficie(sup),
            figura_smile(smile, int(cfg_sup["smile_du"]), float(cfg_sup["smile_spot"]))]
    divs = [pio.to_html(f, full_html=False, include_plotlyjs=(i == 0), config={"displaylogo": False})
            for i, f in enumerate(figs)]

    t_di1 = pd.DataFrame({
        "contrato": di1["contrato"], "vencimento": [d.strftime("%d/%m/%Y") for d in di1["vencimento"]],
        "DU": di1["du"], "taxa": [_num(v, 3, pct=True) for v in di1["taxa"]],
        "PU": [_num(v, 2) for v in di1["pu"]], "DV01 (R$/contrato)": [_num(v, 2) for v in di1["dv01"]],
    })
    t_op = pd.DataFrame({
        "id": opcoes["id"], "modelo": opcoes["modelo"], "tipo": opcoes["tipo"],
        "subjacente": [_num(v, 2) for v in opcoes["subjacente"]], "strike": [_num(v, 2) for v in opcoes["strike"]],
        "DU": opcoes["du"], "taxa pré": [_num(v, 2, pct=True) for v in opcoes["taxa_pre"]],
        "vol": [_num(v, 1, pct=True) for v in opcoes["vol"]], "preço": [_num(v, 4) for v in opcoes["preco"]],
        "delta": [_num(v, 4) for v in opcoes["delta"]], "gamma": [_num(v, 5) for v in opcoes["gamma"]],
        "vega (1 p.p.)": [_num(v, 4) for v in opcoes["vega_1pp"]], "theta (1 DU)": [_num(v, 4) for v in opcoes["theta_du"]],
        "rho (1 p.p.)": [_num(v, 4) for v in opcoes["rho_1pp"]],
        "prêmio observado": [_num(v, 4) for v in opcoes["premio_observado"]],
        "vol implícita": [_num(v, 2, pct=True) for v in opcoes["vol_implicita"]],
        "obs.": opcoes["obs_vol_implicita"],
    })
    t_fer = pd.DataFrame({"data": [d.strftime("%d/%m/%Y") for d in feriados["data"]],
                          "dia": feriados["dia_semana"], "feriado": feriados["nome"]})

    gerado = datetime.now().strftime("%d/%m/%Y %H:%M")
    corpo = f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Precificação de derivativos</title>
<style>
:root {{ --fundo:#fcfcfb; --tinta:#0b0b0b; --tinta2:#52514e; --borda:#e6e5e1; --destaque:#2a78d6; }}
body {{ margin:0; background:var(--fundo); color:var(--tinta); font:15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width:1100px; margin:0 auto; padding:24px 16px 48px; }}
h1 {{ font-size:26px; margin:0 0 4px; }} h2 {{ font-size:19px; margin:36px 0 8px; border-bottom:1px solid var(--borda); padding-bottom:6px; }}
.sub {{ color:var(--tinta2); margin:0 0 16px; }}
.aviso {{ border-left:3px solid var(--destaque); padding:8px 12px; background:#f1f6fd; margin:12px 0; }}
.tabela {{ overflow-x:auto; }} table {{ border-collapse:collapse; font-size:13px; font-variant-numeric:tabular-nums; }}
th, td {{ padding:5px 10px; border-bottom:1px solid var(--borda); text-align:right; white-space:nowrap; }}
th {{ color:var(--tinta2); font-weight:600; }} .txt {{ text-align:left; }}
.grade2 {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }} @media (max-width:800px) {{ .grade2 {{ grid-template-columns:1fr; }} }}
</style></head><body><main>
<h1>Precificação de derivativos: curva pré, DI1 e opções</h1>
<p class="sub">Gerado em {gerado}. Curva: {html.escape(rc.fonte)}.</p>
<div class="aviso">Exemplo didático. As opções, a superfície de volatilidade e (sem acesso à B3) a curva são sintéticas.</div>

<h2>Curva pré e interpolação</h2>
<p>Flat-forward 252 mantém a taxa a termo constante entre vértices (degraus no gráfico de termo). A spline
é suave na taxa à vista, mas a taxa a termo oscila entre os vértices.</p>
<div class="grade2"><div>{divs[0]}</div><div>{divs[1]}</div></div>

<h2>Futuros de DI1 (PU teórico pela curva)</h2>
<p>PU = 100.000 / (1 + taxa)<sup>DU/252</sup>. DV01 = variação do PU para +1 ponto-base. Vencimentos teóricos
(1º dia útil de cada mês) contados a partir de {rc.data_curva:%d/%m/%Y}.</p>
{_tabela(t_di1)}

<h2>Opções: preço, gregas e vol implícita</h2>
<p>Taxa contínua r = ln(1 + taxa pré no prazo) e T = DU/252. Vega e rho por 1 ponto percentual; theta por dia útil.
Quando não existe vol que explique o prêmio (fora dos limites de não arbitragem), a vol implícita é n/d com o motivo.</p>
{_tabela(t_op)}

<h2>Superfície de volatilidade (sintética)</h2>
{divs[2]}
{divs[3]}

<h2>Feriados nacionais de {rc.data_curva.year} (gerados por regra)</h2>
{_tabela(t_fer)}
</main></body></html>"""
    arquivo = Path(arquivo)
    arquivo.write_text(corpo, encoding="utf-8")
    return arquivo
