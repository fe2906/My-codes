"""
Relatório HTML do Monitor de Trigo (versão 2, nov/2026).

Lê o resultado do score_engine.compute_all() e as imagens de satélite e gera um HTML único
(gráficos e imagens embutidos). Todo número que aparece aqui vem do resultado ou do
estudo_fatores.json desta execução: nada de mercado fica digitado no texto.
"""
from __future__ import annotations

import base64
import html
import io
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(os.path.abspath(__file__)).parent.parent   # sem resolve(): ele troca L: pelo caminho UNC
sys.path.insert(0, str(RAIZ))

from modules import satellite_imagery  # noqa: E402
from score_engine import br  # noqa: E402

# Tokens da paleta de referência (modo escuro): superfície, tinta e 3 cores categóricas em ordem fixa.
# Alta/baixa usam o par divergente azul <-> vermelho, sempre com seta e texto (nunca só cor).
T = {"page": "#0d0d0d", "surface": "#1a1a19", "ink": "#f0efec", "ink2": "#c3c2b7", "muted": "#898781",
     "grid": "#2c2c2a", "axis": "#383835", "s1": "#3987e5", "s2": "#d95926", "s3": "#199e70",
     "alta": "#3987e5", "baixa": "#e66767", "neutro": "#898781", "warn": "#fab219"}


def e(x) -> str:
    return html.escape("" if x is None else str(x))


def pct(x, n=0, sinal=False):
    s = br(x, n, sinal)
    return s if s == "n/d" else s + "%"


def seta(v, leve=0.25):
    if v is None or not np.isfinite(v):
        return "<span class='neu'>• n/d</span>"
    if v >= leve:
        return f"<span class='alta'>▲ {br(v, 2, True)}</span>"
    if v <= -leve:
        return f"<span class='baixa'>▼ {br(v, 2, True)}</span>"
    return f"<span class='neu'>• {br(v, 2, True)}</span>"


def barra_nota(v):
    """Barra centrada de −2 a +2 com o valor escrito ao lado."""
    if v is None or not np.isfinite(v):
        return "<span class='neu'>n/d</span>"
    w = min(abs(v), 2) / 2 * 50
    cor = T["alta"] if v > 0 else T["baixa"]
    lado = f"left:50%;width:{w:.1f}%" if v > 0 else f"left:{50 - w:.1f}%;width:{w:.1f}%"
    return (f"<div class='nb'><div class='nb0'></div><div class='nb1' style='{lado};background:{cor}'></div></div>"
            f"<span class='nbv'>{br(v, 2, True)}</span>")


# =============================================================== gráficos
def _seguro(fn, *args):
    """Gráfico que falha (série vazia etc.) some do relatório em vez de derrubar tudo."""
    try:
        return fn(*args)
    except Exception as ex:
        print(f"[relatorio] gráfico {fn.__name__} não gerado: {ex}")
        return None


def _fig_png(fig) -> str:
    import matplotlib.pyplot as plt
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=120, bbox_inches="tight", facecolor=T["surface"])
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _estilo(ax):
    ax.set_facecolor(T["surface"])
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(T["axis"])
    ax.tick_params(colors=T["muted"], labelsize=8.5)
    ax.grid(axis="y", color=T["grid"], linewidth=0.8)
    ax.set_axisbelow(True)


def grafico_precos(p: pd.DataFrame) -> str | None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ini = p.index.max() - pd.Timedelta(days=730)
    q = p.loc[ini:]
    series = []
    if "w1" in q:
        series.append(("Chicago (SRW)", q["w1"] / 100 / 0.0272155, T["s1"]))
    if "kw1" in q:
        series.append(("Kansas (HRW)", q["kw1"] / 100 / 0.0272155, T["s2"]))
    if "matif1" in q and "eurusd" in q:
        series.append(("Paris (Matif)", q["matif1"] * q["eurusd"].ffill(), T["s3"]))
    if not series:
        return None
    fig, ax = plt.subplots(figsize=(9.6, 3.8), facecolor=T["surface"])
    _estilo(ax)
    for nome, s, cor in series:
        s = s.dropna()
        ax.plot(s.index, s.values, color=cor, linewidth=1.6, label=nome)
        ax.annotate(f"{nome} {br(s.iloc[-1], 0)}", (s.index[-1], s.iloc[-1]), xytext=(6, 0),
                    textcoords="offset points", color=T["ink2"], fontsize=8.5, va="center")
    ax.set_ylabel("US$/t (1º vencimento)", color=T["muted"], fontsize=9)
    leg = ax.legend(loc="upper left", fontsize=8.5, frameon=False, ncol=3)
    for t in leg.get_texts():
        t.set_color(T["ink2"])
    ax.margins(x=0.12)
    return _fig_png(fig)


def grafico_score(p: pd.DataFrame, hist: pd.Series, regras) -> str | None:
    """Dois painéis com o mesmo eixo de tempo (sem eixo duplo): preço em cima, score embaixo."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if hist is None or hist.empty:
        return None
    ini = hist.index.max() - pd.Timedelta(days=3 * 365)
    h = hist.loc[ini:]
    w1 = (p["w1"] / 100 / 0.0272155).resample("W-FRI").last().loc[ini:]
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(9.6, 4.8), sharex=True, facecolor=T["surface"],
                                 gridspec_kw={"height_ratios": [1.1, 1]})
    for ax in (a1, a2):
        _estilo(ax)
    a1.plot(w1.index, w1.values, color=T["s1"], linewidth=1.5)
    a1.set_ylabel("Chicago US$/t", color=T["muted"], fontsize=9)
    a2.fill_between(h.index, 0, h.clip(lower=0).values, color=T["alta"], alpha=0.35, linewidth=0)
    a2.fill_between(h.index, 0, h.clip(upper=0).values, color=T["baixa"], alpha=0.35, linewidth=0)
    a2.plot(h.index, h.values, color=T["ink2"], linewidth=1.0)
    a2.axhline(0, color=T["axis"], linewidth=1.0)
    for y in (regras["limiar_forte"], -regras["limiar_forte"]):
        a2.axhline(y, color=T["grid"], linewidth=1.0)
        a2.annotate("sinal forte" if y > 0 else "sinal forte", (h.index[0], y), xytext=(2, 3 if y > 0 else -10),
                    textcoords="offset points", color=T["muted"], fontsize=7.5)
    a2.set_ylim(-2.1, 2.1)
    a2.set_ylabel("score de direção", color=T["muted"], fontsize=9)
    a2.annotate(f"hoje {br(h.iloc[-1], 2, True)}", (h.index[-1], h.iloc[-1]), xytext=(6, 0),
                textcoords="offset points", color=T["ink"], fontsize=8.5, va="center")
    a2.margins(x=0.08)
    fig.tight_layout(h_pad=0.6)
    return _fig_png(fig)


def grafico_cot(cot: pd.DataFrame) -> str | None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    c = cot.dropna(subset=["mm_long", "mm_short", "oi"]).copy()
    if c.empty:
        return None
    c["net"] = (c["mm_long"] - c["mm_short"]) / c["oi"] * 100
    c = c.loc[c.index.max() - pd.Timedelta(days=5 * 365):]
    fig, ax = plt.subplots(figsize=(9.6, 3.0), facecolor=T["surface"])
    _estilo(ax)
    ax.plot(c.index, c["net"], color=T["s1"], linewidth=1.5)
    ax.axhline(0, color=T["axis"], linewidth=1.0)
    ax.set_ylabel("net managed money\n(% do open interest)", color=T["muted"], fontsize=9)
    ax.annotate(f"{br(c['net'].iloc[-1], 1, True)}% em {c.index[-1]:%d/%m/%Y}", (c.index[-1], c["net"].iloc[-1]),
                xytext=(6, 0), textcoords="offset points", color=T["ink"], fontsize=8.5, va="center")
    ax.margins(x=0.14)
    return _fig_png(fig)


def grafico_estoques(estudo: dict, est: dict, p: pd.DataFrame) -> str | None:
    """Dispersão estoque/uso dos exportadores x preço médio da safra (relação inversa)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    serie = (estudo.get("fundamentos") or {}).get("serie") or []
    df = pd.DataFrame(serie).dropna(subset=["su_exportadores", "preco_medio_usd_t"])
    if df.empty:
        return None
    fig, ax = plt.subplots(figsize=(6.8, 4.0), facecolor=T["surface"])
    _estilo(ax)
    ax.grid(axis="x", color=T["grid"], linewidth=0.8)
    ax.scatter(df["su_exportadores"], df["preco_medio_usd_t"], s=34, color=T["s1"], edgecolor=T["surface"], linewidth=2, zorder=3)
    destaque = set(df["safra"].astype(int).tail(4)) | {2007, 2010, 2012}
    for _, r in df.iterrows():
        if int(r["safra"]) in destaque:
            ax.annotate(f"{int(r['safra'])}/{str(int(r['safra']) + 1)[2:]}", (r["su_exportadores"], r["preco_medio_usd_t"]),
                        xytext=(5, 4), textcoords="offset points", color=T["ink2"], fontsize=8)
    # safra atual: estoque/uso do USDA e preço médio desde o início da safra (parcial)
    try:
        ano = int(est["safra"][:4])
        s = p["w1"].dropna().loc[f"{ano}-07-01":] / 100 / 0.0272155
        if len(s) > 20:
            ax.scatter([est["su"]], [s.mean()], s=60, facecolor="none", edgecolor=T["ink"], linewidth=1.6, zorder=4)
            ax.annotate(f"{est['safra']} (preço parcial)", (est["su"], s.mean()), xytext=(6, -12),
                        textcoords="offset points", color=T["ink"], fontsize=8)
    except Exception:
        pass
    ax.set_xlabel("estoque final ÷ (consumo + exportação) dos 8 exportadores, %", color=T["muted"], fontsize=9)
    ax.set_ylabel("Chicago, média da safra (US$/t)", color=T["muted"], fontsize=9)
    return _fig_png(fig)


# =============================================================== HTML
CSS = f"""
<style>
:root{{color-scheme:dark}}
*{{box-sizing:border-box}}
body{{margin:0;background:{T['page']};color:{T['ink']};font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
     font-size:14px;line-height:1.5}}
.wrap{{max-width:1180px;margin:0 auto;padding:24px 16px 48px}}
h1{{font-size:26px;margin:0 0 4px;font-weight:600}}
h2{{font-size:19px;margin:34px 0 10px;font-weight:600;padding-bottom:6px;border-bottom:1px solid {T['axis']}}}
h3{{font-size:15px;margin:20px 0 8px;color:{T['ink2']};font-weight:600}}
p{{margin:8px 0}}
.sub{{color:{T['muted']};font-size:12.5px}}
.panel{{background:{T['surface']};border:1px solid rgba(255,255,255,.10);border-radius:8px;padding:16px 18px;margin:14px 0}}
.avisos{{border-left:3px solid {T['warn']}}}
.avisos li{{margin:3px 0;color:{T['ink2']}}}
.hero{{display:flex;flex-wrap:wrap;gap:18px;align-items:flex-end}}
.hero .lab{{font-size:13px;color:{T['muted']}}}
.hero .big{{font-size:34px;font-weight:700;line-height:1.1}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin-top:12px}}
.tile{{background:{T['page']};border:1px solid rgba(255,255,255,.08);border-radius:6px;padding:10px 12px}}
.tile .k{{font-size:12px;color:{T['muted']}}}
.tile .v{{font-size:20px;font-weight:600;margin-top:2px}}
.tile .d{{font-size:12px;color:{T['ink2']}}}
.alta{{color:{T['alta']};font-weight:600}} .baixa{{color:{T['baixa']};font-weight:600}} .neu{{color:{T['ink2']}}}
table{{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px}}
th,td{{padding:6px 8px;text-align:left;border-bottom:1px solid {T['grid']};vertical-align:top}}
th{{color:{T['muted']};font-weight:600;font-size:11.5px;text-transform:uppercase;letter-spacing:.02em}}
td.n,th.n{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
.scroll{{overflow-x:auto}}
img.chart{{max-width:100%;border-radius:6px;display:block;margin:8px 0}}
.nb{{position:relative;display:inline-block;width:90px;height:8px;background:{T['grid']};border-radius:4px;vertical-align:middle}}
.nb0{{position:absolute;left:50%;top:-2px;width:1px;height:12px;background:{T['muted']}}}
.nb1{{position:absolute;top:0;height:8px;border-radius:4px}}
.nbv{{display:inline-block;width:46px;text-align:right;font-variant-numeric:tabular-nums;margin-left:6px}}
.ev{{font-size:12px;color:{T['ink2']}}}
.tag{{display:inline-block;font-size:11px;padding:1px 7px;border-radius:10px;border:1px solid {T['axis']};color:{T['ink2']};margin-right:4px}}
.tag.ok{{border-color:{T['alta']};color:{T['alta']}}}
.satgrid{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0}}
@media(max-width:700px){{.satgrid{{grid-template-columns:1fr}}}}
.satgrid figure{{margin:0;background:{T['page']};padding:6px;border-radius:6px}}
.satgrid img{{width:100%;display:block;border-radius:4px}}
figcaption{{font-size:12px;color:{T['muted']};text-align:center;margin-top:4px}}
.news li{{margin:5px 0}}
.news a{{color:{T['ink']};text-decoration:none;border-bottom:1px dotted {T['muted']}}}
.news .meta{{font-size:11.5px;color:{T['muted']}}}
details summary{{cursor:pointer;color:{T['ink2']};margin:6px 0}}
.foot{{margin-top:36px;padding-top:12px;border-top:1px solid {T['axis']};color:{T['muted']};font-size:12px}}
</style>
"""


def _tab_precos(pr):
    lin = ["<div class='scroll'><table><tr><th>Contrato</th><th class='n'>Último</th><th class='n'>US$/t</th>"
           "<th class='n'>1 sem.</th><th class='n'>1 mês</th><th class='n'>3 meses</th><th class='n'>12 meses</th>"
           "<th class='n'>Posição na faixa de 52 sem.</th></tr>"]
    for x in pr:
        cod = f" <span class='sub'>({e(x['contrato'])})</span>" if x.get("contrato") else ""
        cels = "".join(f"<td class='n'>{pct(x[k], 1, True)}</td>" for k in ("r1s", "r1m", "r3m", "r12m"))
        fonte = x["fonte_ret"] if x["fonte_ret"].startswith("curva") else f"variação pelo {x['fonte_ret']}"
        lin.append(f"<tr><td>{e(x['nome'])}{cod}<div class='sub'>{e(x['data'])} · {e(fonte)}</div></td>"
                   f"<td class='n'>{br(x['ultimo'], 2 if x['ultimo'] < 50 else 2)} {e(x['unid'])}</td>"
                   f"<td class='n'>{br(x['usd_t'], 1) if x.get('usd_t') else '—'}</td>{cels}"
                   f"<td class='n'>{pct(x['faixa52'], 0)}</td></tr>")
    lin.append("</table></div>")
    return "".join(lin)


def _ev_direcao(ev):
    if not ev:
        return "<span class='ev'>sem teste</span>"
    tag = "<span class='tag ok'>aprovado</span>" if ev.get("veredito") == "aprovado" else f"<span class='tag'>{e(ev.get('veredito'))}</span>"
    return (f"{tag}<div class='ev'>IC 4 sem. {br(ev.get('ic4'), 2, True)} (t {br(ev.get('t4'), 1, True)}) · "
            f"13 sem. {br(ev.get('ic13'), 2, True)} (t {br(ev.get('t13'), 1, True)}) · acerto balanceado 13 sem. "
            f"{pct(ev.get('bal13'), 0)} · últimos 3 anos IC {br(ev.get('ic13_3a'), 2, True)} · desde {e(ev.get('desde'))}</div>")


def _placar(res):
    d, pz = res["direcao"], res["pressao"]
    lin = ["<div class='scroll'><table><tr><th>Bloco</th><th>Fator</th><th>Leitura de hoje</th><th>Nota (−2 a +2)</th>"
           "<th class='n'>Peso</th><th class='n'>Contribuição</th><th>Evidência histórica</th></tr>"]
    for bloco, b, evf in (("Direção<div class='sub'>testado</div>", d, lambda f: _ev_direcao(f.get("evidencia"))),
                          ("Pressão atual<div class='sub'>contexto</div>", pz, lambda f: f"<div class='ev'>{e(f.get('evidencia_txt'))}</div>")):
        for i, f in enumerate(b["fatores"]):
            man = (f"<div class='sub'>peso manual: {e(f['motivo_manual'])}</div>" if f.get("peso_manual") is not None else "")
            lin.append(f"<tr><td>{bloco if i == 0 else ''}</td><td>{e(f['nome'])}<div class='sub'>{e(f['regra'])}</div>{man}</td>"
                       f"<td>{e(f['leitura'])}</td><td style='white-space:nowrap'>{barra_nota(f['nota'])}</td>"
                       f"<td class='n'>{pct(f['peso_final'] * 100, 0)}</td><td class='n'>{br(f['contrib'], 2, True)}</td>"
                       f"<td>{evf(f)}</td></tr>")
        lin.append(f"<tr><td></td><td colspan='4'><b>Score {('de direção' if b is d else 'de pressão')}</b></td>"
                   f"<td class='n'><b>{br(b['score'], 2, True)}</b></td><td>{e(b['classe'])}</td></tr>")
    lin.append("</table></div>")
    return "".join(lin)


def _data_br(iso):
    try:
        return datetime.strptime(str(iso), "%Y-%m-%d").strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "n/d"


def _bloco_satelite(c, imagens, imagens_puladas):
    """Fotos de satélite antes x depois das regiões mais relevantes agora (o que a v1 tinha e o usuário usa)."""
    tab = c["tabela"]
    out = ["<h3>4.2 Satélite — antes e depois nas regiões que mais pesam agora</h3>"]
    if not imagens:
        if imagens_puladas:
            out.append("<p class='panel'>Imagens de satélite não incluídas nesta execução (versão rápida, "
                       "<code>--sem-imagens</code>). Rode o <b>rodar.bat</b> para gerar o relatório com as fotos.</p>")
        else:
            out.append("<p class='sub'>Sem imagens nesta execução.</p>")
        return "".join(out)
    out.append("<p class='sub'>Regiões escolhidas por peso na exportação × sensibilidade da lavoura × anomalia de clima "
               "(no máximo 2 por país); mudam conforme o mês. NASA Worldview: NDVI de 8 dias do MODIS (verde = vegetação "
               "vigorosa; marrom/amarelo = solo exposto ou lavoura seca/madura) e cor real (a imagem com menos nuvem em até "
               "6 dias, entre VIIRS e MODIS). Como ler: na maturação e na colheita o NDVI cai e a cor fica amarela/marrom, e "
               "isso é normal; o sinal de problema é NDVI caindo na floração/enchimento ou lavoura que não fica verde depois "
               "do plantio.</p>")
    for nome, cam in imagens.items():
        lin = tab[tab["regiao"] == nome].iloc[0] if isinstance(tab, pd.DataFrame) and (tab["regiao"] == nome).any() else None
        if lin is not None:
            cab = (f"{e(nome)} <span class='sub'>— {e(lin['pais_pt'])} · fase {e(lin['fase'])} · chuva 30 dias "
                   f"{pct(lin.get('chuva_30d_pct'), 0)} do normal · previsão 16 dias {pct(lin.get('chuva_16d_pct'), 0)} do "
                   f"normal · estresse {br(lin.get('estresse'), 2, True)}</span>")
        else:
            cab = e(nome)
        out.append(f"<h3 style='margin-top:18px'>{cab}</h3>")
        for chave, rot in (("ndvi", "NDVI 8 dias"), ("truecolor", "Cor real")):
            x = cam.get(chave) or {}
            a, b = satellite_imagery.b64_data_uri(x.get("before_path")), satellite_imagery.b64_data_uri(x.get("now_path"))

            def leg(qual, x=x):
                cmd = x.get(f"camada_{qual}")
                return _data_br(x.get("date_" + qual)) + (f", {e(cmd)}" if cmd else "")
            if a and b:
                out.append(f"<div class='satgrid'><figure><img src='{a}' alt='{e(rot)} antes'/><figcaption>ANTES ({e(rot)}) — "
                           f"{leg('before')}</figcaption></figure><figure><img src='{b}' alt='{e(rot)} depois'/>"
                           f"<figcaption>DEPOIS ({e(rot)}) — {leg('now')}</figcaption></figure></div>")
            else:
                out.append(f"<p class='sub'>{e(rot)}: sem imagem limpa (nuvem ou falha do satélite) nas datas tentadas.</p>")
    return "".join(out)


def _secao_clima(res, imagens, imagens_puladas=False):
    c = res["clima"]
    out = []
    out.append(f"<p>O índice soma a anomalia de chuva, temperatura máxima e umidade do solo de cada região "
               f"(30 dias observados até {e(c['obs_ate'])} e 16 dias de previsão), comparada com a mesma janela do "
               f"calendário em 1991–2020, vezes o peso da região na exportação mundial e a sensibilidade da lavoura "
               f"no mês. Índice de hoje: <b>{br(c['indice'], 2, True)}</b> (desvio histórico {br(c['sigma'], 2)}; "
               f"positivo = mais seco/quente que o normal = pressão de alta).</p>")
    pdf = c["paises"]
    if isinstance(pdf, pd.DataFrame) and not pdf.empty:
        out.append("<h3>4.1 Peso de cada país neste mês</h3><p class='sub'>Participação na exportação (USDA, média de 5 safras) "
                   "× sensibilidade média da lavoura no mês. Muda sozinho todo mês: em maio–junho dominam Rússia, UE e "
                   "Ucrânia; em outubro–novembro, Argentina e Austrália.</p>")
        out.append("<div class='scroll'><table><tr><th>País</th><th class='n'>Exportação mundial</th><th class='n'>Sensibilidade no mês</th>"
                   "<th class='n'>Peso agora</th><th class='n'>Estresse médio (z)</th><th class='n'>Contribuição ao índice</th></tr>")
        for _, r in pdf.iterrows():
            nota_pais = "" if r["exportador"] else " <span class='sub'>(comparação: quase não exporta)</span>"
            out.append(f"<tr><td>{e(r['pais_pt'])}{nota_pais}</td><td class='n'>{pct(r['export_pct'], 1)}</td>"
                       f"<td class='n'>{br(r['sens_mes'], 2)}</td><td class='n'>{pct(r.get('peso_agora_pct'), 0) if r['exportador'] else '—'}</td>"
                       f"<td class='n'>{br(r['estresse_medio'], 2, True)}</td><td class='n'>{br(r['contrib'], 3, True)}</td></tr>")
        out.append("</table></div>")
    out.append(_bloco_satelite(c, imagens, imagens_puladas))
    tab = c["tabela"]
    if isinstance(tab, pd.DataFrame) and not tab.empty:
        top = tab[tab["exportador"]].sort_values("relevancia", ascending=False).head(14)
        out.append("<h3>4.3 Regiões que mais pesam agora (números)</h3><div class='scroll'><table><tr><th>Região</th><th>Fase</th>"
                   "<th class='n'>Chuva 30 dias</th><th class='n'>% do normal</th><th class='n'>Tmax vs normal</th>"
                   "<th class='n'>Previsão 16 dias</th><th class='n'>% do normal</th><th class='n'>Estresse (z)</th></tr>")
        for _, r in top.iterrows():
            out.append(f"<tr><td>{e(r['regiao'])} <span class='sub'>({e(r['pais_pt'])})</span></td><td>{e(r['fase'])}</td>"
                       f"<td class='n'>{br(r.get('chuva_30d'), 0)} mm</td><td class='n'>{pct(r.get('chuva_30d_pct'), 0)}</td>"
                       f"<td class='n'>{br(r.get('tmax_30d_anom'), 1, True)} °C</td><td class='n'>{br(r.get('chuva_16d_prev'), 0)} mm</td>"
                       f"<td class='n'>{pct(r.get('chuva_16d_pct'), 0)}</td><td class='n'>{br(r.get('estresse'), 2, True)}</td></tr>")
        out.append("</table></div><p class='sub'>Previsão: Open-Meteo; normal: NASA POWER 1991–2020 (fontes diferentes: "
                   "a % do normal da previsão é aproximada).</p>")
        comp = tab[tab["pais"].isin(["India", "China"])]
        if not comp.empty:
            out.append("<details><summary>Índia e China (comparação: grandes produtores, quase não exportam)</summary>"
                       "<div class='scroll'><table><tr><th>Região</th><th>Fase</th><th class='n'>Chuva 30 dias % normal</th>"
                       "<th class='n'>Estresse (z)</th></tr>")
            for _, r in comp.iterrows():
                out.append(f"<tr><td>{e(r['regiao'])} ({e(r['pais_pt'])})</td><td>{e(r['fase'])}</td>"
                           f"<td class='n'>{pct(r.get('chuva_30d_pct'), 0)}</td><td class='n'>{br(r.get('estresse'), 2, True)}</td></tr>")
            out.append("</table></div></details>")
    return "".join(out)


def _secao_noticias(nt):
    if not nt.get("n"):
        return "<p>Sem manchetes nesta execução.</p>"
    out = [f"<p>{nt['n']} manchetes de {nt['dias']} dias (Google News): <span class='alta'>▲ {nt['alta']} de alta</span>, "
           f"<span class='baixa'>▼ {nt['baixa']} de baixa</span>, {nt['neutras']} neutras. A direção é a que a manchete sugere "
           "para o preço mundial: menos oferta exportável ou mais demanda = alta; mais oferta (ex.: “porto embarca mais um navio "
           "de trigo”) = baixa. Classificação por regras: confira as manchetes.</p>"]

    def lista(itens, limite=None):
        li = []
        for m in itens[:limite]:
            dt = m["data"].strftime("%d/%m") if m.get("data") is not None else "—"
            paises = ", ".join(m.get("paises") or [])
            li.append(f"<li><a href='{e(m['link'])}' target='_blank' rel='noopener'>{e(m['titulo'])}</a>"
                      f"<div class='meta'>{dt} · {e(m['fonte'])} · {e(m['motivo'])}{' · ' + e(paises) if paises else ''}</div></li>")
        return "<ul class='news'>" + "".join(li) + "</ul>"

    alta = [m for m in nt["manchetes"] if m["direcao"] > 0]
    baixa = [m for m in nt["manchetes"] if m["direcao"] < 0]
    neut = [m for m in nt["manchetes"] if m["direcao"] == 0]
    out.append(f"<h3><span class='alta'>▲</span> Alta ({len(alta)})</h3>" + lista(alta, 25))
    out.append(f"<h3><span class='baixa'>▼</span> Baixa ({len(baixa)})</h3>" + lista(baixa, 25))
    out.append(f"<details><summary>Neutras ({len(neut)})</summary>{lista(neut, 60)}</details>")
    return "".join(out)


def _secao_estoques(est, estudo, p):
    out = [f"<p>{e(est['leitura'])}. Estoque/uso do mundo sem China: {pct(est['su_mundo_ex_china'], 1)}. "
           f"A China guarda {pct(est.get('china_pct_estoque_mundial'), 0)} do estoque mundial de trigo nesta safra e não "
           "o oferece ao mercado; por isso o número que se relaciona com o preço é o dos exportadores.</p>"]
    fu = estudo.get("fundamentos") or {}
    if fu:
        out.append(f"<p class='sub'>Teste (safras desde {fu.get('desde')}): correlação entre estoque/uso e o log do preço "
                   f"médio da safra = {br(fu.get('corr_su_exportadores_vs_log_preco'), 2, True)} para os exportadores, "
                   f"{br(fu.get('corr_su_mundo_ex_china_vs_log_preco'), 2, True)} para o mundo sem China e "
                   f"{br(fu.get('corr_su_mundo_vs_log_preco'), 2, True)} para o mundo. Os dados do USDA são os revisados "
                   "(não os da época), então é relação de nível, não teste de previsão.</p>")
    g = _seguro(grafico_estoques, estudo, est, p)
    if g:
        out.append(f"<img class='chart' src='{g}' alt='Estoque/uso dos exportadores x preço médio da safra'/>")
    out.append(f"<div class='scroll'><table><tr><th>País (milhões de t)</th><th class='n'>Produção {e(est['safra'])}</th>"
               "<th class='n'>safra anterior</th><th class='n'>Exportação</th><th class='n'>anterior</th>"
               "<th class='n'>Estoque final</th><th class='n'>anterior</th></tr>")
    for r in est["tabela"]:
        out.append(f"<tr><td>{e(r['pais'])}</td>" + "".join(
            f"<td class='n'>{br(r[k], 1)}</td>" for k in ("prod_atual", "prod_ant", "exp_atual", "exp_ant", "est_atual", "est_ant")) + "</tr>")
    out.append(f"</table></div><p class='sub'>Fonte: USDA FAS PSD Online, revisão {e(est['revisao'])}.</p>")
    return "".join(out)


def _secao_evidencia(res):
    es = res.get("estudo") or {}
    if not es:
        return "<p>Teste de fatores não encontrado nesta execução.</p>"
    out = [f"<p>Rodado em {e(es.get('gerado_em'))} com dados até {e(es.get('ultimo_dado'))}. Retorno de referência: "
           "índice Bloomberg de trigo de Chicago (BCOMWH, excess return): o que ganha quem fica comprado no futuro rolando "
           "os vencimentos. Como o trigo quase sempre está em contango, esse índice cai na maior parte das janelas; por isso "
           "o acerto é medido <b>balanceado</b> (média do acerto nas altas e nas baixas): 50% = moeda.</p>"]
    out.append("<h3>Fatores de mercado (semanal)</h3><div class='scroll'><table><tr><th>Fator</th><th class='n'>IC 4 sem.</th>"
               "<th class='n'>t</th><th class='n'>IC 13 sem.</th><th class='n'>t</th><th class='n'>Acerto bal. 13 sem.</th>"
               "<th class='n'>IC 13 sem. por período<br>1999–07 · 08–16 · 17–26</th><th class='n'>IC últimos 3 anos</th><th>Resultado</th></tr>")
    for t in es.get("fatores", []):
        a, b = t.get("h4") or {}, t.get("h13") or {}
        subs = " · ".join(br(v, 2, True) for v in (b.get("ic_sub") or []))
        tag = "ok" if t.get("veredito") == "aprovado" else ""
        out.append(f"<tr><td>{e(t.get('nome'))}<div class='sub'>{e(t.get('descricao'))}</div></td>"
                   f"<td class='n'>{br(a.get('ic'), 3, True)}</td><td class='n'>{br(a.get('t_hac'), 1, True)}</td>"
                   f"<td class='n'>{br(b.get('ic'), 3, True)}</td><td class='n'>{br(b.get('t_hac'), 1, True)}</td>"
                   f"<td class='n'>{pct(b.get('acerto_bal'), 1)}</td><td class='n'>{subs}</td>"
                   f"<td class='n'>{br(b.get('ic_3a'), 2, True)}</td><td><span class='tag {tag}'>{e(t.get('veredito'))}</span></td></tr>")
    mt = es.get("multiplos_testes") or {}
    out.append("</table></div><p class='sub'>O teste usa a mesma nota do score (z contra 3 anos, limitada a ±2). Critério: "
               "IC positivo com t ≥ 2 (erro de Newey-West) em 4 ou 13 semanas e IC positivo em pelo menos 2 dos 3 períodos. "
               "As duas “hipóteses invertidas” (reversão e fluxo contrário) são a leitura oposta de momentum e fluxo, "
               "escolhida depois de ver o resultado: não contam como evidência independente."
               + (f" Foram {mt.get('n_testes')} testes; só por acaso, cerca de {br(mt.get('falsos_esperados'), 0)} "
                  "passaria com t ≥ 2." if mt else "") + "</p>")
    cl = es.get("clima") or {}
    nomes = [("idx_exportacao", "Ponderado por exportação × fase da lavoura (usado no score)"),
             ("idx_producao", "Ponderado por produção × fase (inclui Índia e China)"),
             ("idx_exportacao_sem_sazon", "Ponderado por exportação, sem fase da lavoura"),
             ("idx_antigo_sem_guerra", "Como o relatório antigo: por produção, sem Rússia e Ucrânia"),
             ("idx_exportacao_so_seca", "Exportação × fase, só seca (chuva acima do normal não conta)"),
             ("safra_Ukraine", "Só Ucrânia"), ("safra_Russia", "Só Rússia"), ("safra_Canada", "Só Canadá"),
             ("safra_USA", "Só EUA"), ("safra_EU", "Só UE"), ("safra_Australia", "Só Austrália"),
             ("safra_Argentina", "Só Argentina"), ("safra_India", "Só Índia"), ("safra_China", "Só China")]
    out.append("<h3>Clima (mensal, desde 1992)</h3><div class='scroll'><table><tr><th>Índice de seca/calor</th><th class='n'>n</th>"
               "<th class='n'>Corr. com o trigo no mesmo mês</th><th class='n'>t</th><th class='n'>Corr. com o mês seguinte</th></tr>")
    for k, rot in nomes:
        v = cl.get(k)
        if v:
            out.append(f"<tr><td>{e(rot)}</td><td class='n'>{v['n']}</td><td class='n'>{br(v['corr_mesmo_mes'], 3, True)}</td>"
                       f"<td class='n'>{br(v['t_mesmo_mes'], 1, True)}</td><td class='n'>{br(v['corr_mes_seguinte'], 3, True)}</td></tr>")
    ie, ii, ic_ = cl.get("idx_exportacao") or {}, cl.get("safra_India") or {}, cl.get("safra_China") or {}
    leit = []
    if ie:
        sig = "fraca e sem significância estatística a 5%" if abs(ie.get("t_mesmo_mes") or 0) < 2 else "estatisticamente significativa"
        leit.append(f"o índice usado no score (pesos de exportação de cada safra) tem correlação "
                    f"{br(ie.get('corr_mesmo_mes'), 2, True)} com o preço no mesmo mês ({sig})")
    if ii and ic_ and abs(ii.get("corr_mesmo_mes") or 0) < 0.05 and abs(ic_.get("corr_mesmo_mes") or 0) < 0.05:
        leit.append(f"o clima de Índia ({br(ii.get('corr_mesmo_mes'), 2, True)}) e China "
                    f"({br(ic_.get('corr_mesmo_mes'), 2, True)}) não tem relação com o preço de Chicago")
    proximo = [abs((v or {}).get("corr_mes_seguinte") or 0) for k, v in cl.items() if k.startswith("idx_")]
    if proximo and max(proximo) < 0.05:
        leit.append("nenhum índice antecipa o mês seguinte: o mercado precifica o clima na hora, por isso o clima entra "
                    "na pressão atual, não no score de direção")
    out.append("</table></div><p class='sub'>" + ("Leitura: " + "; ".join(leit) + ". " if leit else "") +
               "Os pesos de cada país no teste são os da safra de cada ano (Rússia e Ucrânia exportavam pouco nos anos 90). "
               "Limites vistos na análise de nov/2026: o índice não pega 2010 (seca no Volga e Sibéria em julho, fase de peso "
               "menor) nem 2024 (excesso de chuva na França: o índice só trata seca como problema).</p>")
    co = (es.get("combinado") or {}).get("aprovados") or {}
    sel = (es.get("selecao_anual") or {}).get("com_inversao") or {}
    refs = es.get("referencias") or {}
    nomes_f = {t["fator"]: t.get("nome", t["fator"]) for t in es.get("fatores", [])}
    aprovados = co.get("fatores") or []
    lim_f = es.get("limiar_forte", 0.75)
    out.append("<h3>Combinação e comparação (desde 2010)</h3><div class='scroll'><table><tr><th>Regra</th>"
               "<th class='n'>Acerto bal. 4 sem.</th><th class='n'>Acerto bal. 13 sem.</th>"
               f"<th class='n'>Com sinal forte (|score| ≥ {br(lim_f, 2)}), 13 sem.</th><th class='n'>IC 13 sem.</th></tr>")
    linhas = [(f"{len(aprovados)} fatores aprovados, pesos iguais ({', '.join(nomes_f.get(a, a) for a in aprovados)})",
               (co.get("igual") or {})),
              ("Mesmos fatores, pesos móveis pela correlação recente", (co.get("ic_movel") or {})),
              ("Mesmos fatores, multiplicador da prata (0,5× a 2×)", (co.get("multiplic") or {})),
              ("Escolha anual fora da amostra (só com dados até o ano anterior)", sel),
              ("Só momentum de 3 meses (seguir tendência)", refs.get("so_momentum_13s") or {}),
              ("Regra de preço do relatório antigo", refs.get("regra_antiga_preco") or {})]
    for rot, x in linhas:
        a, b = x.get("h4") or {}, x.get("h13") or {}
        out.append(f"<tr><td>{e(rot)}</td><td class='n'>{pct(a.get('acerto_bal'), 1)}</td><td class='n'>{pct(b.get('acerto_bal'), 1)}</td>"
                   f"<td class='n'>{pct(b.get('acerto_forte_bal'), 1)}</td><td class='n'>{br(b.get('ic'), 3, True)}</td></tr>")
    out.append("</table></div>")
    ap = (refs.get("regra_antiga_preco") or {}).get("apos_sinal") or {}
    if ap:
        conclusao = ("; ela seguia tendência num mercado que reverte" if (ap.get("alta_ret13") or 0) < 0 else "")
        out.append(f"<p class='sub'>Regra antiga: depois dos sinais de “rompimento/alta” ({ap['alta_n']} semanas), o índice "
                   f"variou em média {pct(ap['alta_ret4'], 1, True)} em 4 semanas e {pct(ap['alta_ret13'], 1, True)} em 13 "
                   f"semanas{conclusao}.</p>")
    fixo = ((co.get("igual") or {}).get("h13") or {}).get("acerto_bal")
    movel = ((co.get("ic_movel") or {}).get("h13") or {}).get("acerto_bal")
    oos = ((sel.get("h13") or {}).get("acerto_bal"))
    frase_pesos = ""
    if fixo is not None and movel is not None:
        frase_pesos = (f" Pesos móveis acertaram {pct(movel, 1)} contra {pct(fixo, 1)} dos pesos fixos em 13 semanas"
                       + (": não melhoraram, por isso os pesos são fixos e revistos quando o teste é rodado de novo."
                          if movel <= fixo + 1 else ": revise se vale trocar para pesos móveis."))
    out.append(f"<p class='sub'><b>Limites.</b> Os fatores foram escolhidos olhando o histórico inteiro; a escolha feita só "
               f"com dados do passado (linha “escolha anual”) acertou {pct(oos, 1)} em 13 semanas, perto de moeda, porque "
               f"parte da evidência só apareceu depois de 2010.{frase_pesos} Notícias não têm teste: a nota diária fica no "
               "score_historico.csv para medir o acerto.</p>")
    return "".join(out)


def render(res: dict, imagens: dict, p: pd.DataFrame, imagens_puladas: bool = False) -> str:
    regras = res["regras"]
    d, pz = res["direcao"], res["pressao"]
    cls, rot, txt = res["veredito"]
    est, nt, cl = res["estoques"], res["noticias"], res["clima"]
    fonte_cot = ""
    try:
        cot = pd.read_csv(RAIZ / "dados_hist" / "cot_semanal.csv", index_col=0, parse_dates=True)
        fonte_cot = cot.dropna(subset=["mm_long"]).index[-1].strftime("%d/%m/%Y")
    except Exception:
        cot = None
    ult_px = p["trigo_er"].dropna().index[-1]
    A = []
    A.append("<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>"
             "<meta name='viewport' content='width=device-width,initial-scale=1'><title>Monitor de Trigo</title>" + CSS + "</head><body><div class='wrap'>")
    A.append("<h1>Monitor de Trigo</h1>")
    A.append(f"<div class='sub'>Gerado em {res['gerado_em']:%d/%m/%Y %H:%M} · preços Bloomberg até {ult_px:%d/%m/%Y} · "
             f"CFTC {e(fonte_cot)} · clima observado até {e(cl['obs_ate'])} (NASA POWER) + previsão 16 dias (Open-Meteo) · "
             f"USDA PSD revisão {e(est['revisao'])} · notícias Google News {nt.get('dias', 7)} dias</div>")
    if res["avisos"]:
        A.append("<div class='panel avisos'><b>Avisos</b><ul>" + "".join(f"<li>{e(a)}</li>" for a in res["avisos"]) + "</ul></div>")

    # ---------------------------------------------------------- 1. veredito
    cor = "alta" if cls == "bull" else "baixa" if cls == "bear" else "neu"
    simb = "▲" if cls == "bull" else "▼" if cls == "bear" else "•"
    st = d.get("estat") or {}
    b13, b4 = st.get("h13") or {}, st.get("h4") or {}
    fx = d.get("faixa") or {}
    A.append("<h2>1. Veredito — próximas 4 a 13 semanas</h2><div class='panel'>")
    A.append(f"<div class='hero'><div><div class='lab'>Direção</div><div class='big {cor}'>{simb} {e(rot)}</div></div>"
             f"<div><div class='lab'>Score de direção (−2 a +2)</div><div class='big'>{br(d['score'], 2, True)}</div></div></div>")
    A.append(f"<p>{e(txt)}</p>")
    A.append("<div class='tiles'>")
    A.append(f"<div class='tile'><div class='k'>Direção (fatores testados)</div><div class='v'>{seta(d['score'])}</div>"
             f"<div class='d'>{e(d['classe'])}</div></div>")
    A.append(f"<div class='tile'><div class='k'>Pressão atual (clima, notícias, estoques)</div><div class='v'>{seta(pz['score'])}</div>"
             f"<div class='d'>{e(pz['classe'])}</div></div>")
    sel13 = ((((res.get("estudo") or {}).get("selecao_anual") or {}).get("com_inversao") or {}).get("h13") or {})
    A.append(f"<div class='tile'><div class='k'>Acerto histórico do score (balanceado)</div><div class='v'>{pct(b13.get('acerto_bal'), 0)}</div>"
             f"<div class='d'>em 13 semanas ({pct(b4.get('acerto_bal'), 0)} em 4) desde 2010, com os fatores escolhidos "
             f"no histórico inteiro. <b>Fora da amostra</b> (escolha só com o passado): {pct(sel13.get('acerto_bal'), 0)}. "
             "50% = moeda</div></div>")
    if fx:
        A.append(f"<div class='tile'><div class='k'>Score nesta faixa ({fx['n']} semanas desde 2010, ≈ {fx.get('episodios', 'n/d')} "
                 f"episódios independentes)</div>"
                 f"<div class='v'>{pct(fx['ret_13s'], 1, True)}</div><div class='d'>retorno médio em 13 semanas "
                 f"(todas as semanas: {pct(fx['base_ret_13s'], 1, True)}); subiu em {pct(fx['subiu_13s'], 0)} das vezes "
                 f"(todas: {pct(fx['base_subiu_13s'], 0)})</div></div>")
    A.append("</div>")
    A.append("<p class='sub'>Retornos do índice Bloomberg de trigo de Chicago (posição comprada rolando vencimentos, "
             "inclui o custo de rolagem). Semanas seguidas compartilham quase a mesma janela de 13 semanas, então o "
             "número de episódios independentes é bem menor que o de semanas. A seção 8 mostra o teste e os limites.</p>")
    A.append("</div>")

    # ---------------------------------------------------------- 2. placar
    A.append("<h2>2. Placar de fatores</h2>")
    A.append(_placar(res))
    A.append("<div class='panel'><b>Como os pesos mudam</b><ul>"
             "<li><b>Clima:</b> o peso de cada país muda todo mês, pela fase da lavoura × participação na exportação "
             "(seção 4). No teste, ponderar assim fez a correlação com o preço passar de "
             f"{br(((res.get('estudo') or {}).get('clima') or {}).get('idx_exportacao_sem_sazon', {}).get('corr_mesmo_mes'), 2, True)} "
             f"para {br(((res.get('estudo') or {}).get('clima') or {}).get('idx_exportacao', {}).get('corr_mesmo_mes'), 2, True)}.</li>"
             "<li><b>Fatores de direção:</b> pesos iguais, revistos quando o teste é rodado de novo (o .bat refaz o teste "
             "todo mês e avisa se um fator deixar de passar). Pesos que seguem a correlação recente foram testados (seção 8).</li>"
             "<li><b>Manual:</b> qualquer peso pode ser fixado no <code>pesos_trigo.json</code> com o motivo, que aparece no placar.</li>"
             "</ul></div>")

    # ---------------------------------------------------------- 3. mercado
    A.append("<h2>3. Mercado</h2>")
    A.append(_tab_precos(res["precos"]))
    g = _seguro(grafico_precos, p)
    if g:
        A.append(f"<img class='chart' src='{g}' alt='Trigo Chicago, Kansas e Paris em US$/t, 2 anos'/>")
    g = _seguro(grafico_score, p, d.get("hist"), regras)
    if g:
        A.append(f"<img class='chart' src='{g}' alt='Preço em Chicago e score de direção, 3 anos'/>"
                 "<p class='sub'>Score de direção recalculado semana a semana com os pesos atuais (azul = alta, vermelho = baixa).</p>")

    # ---------------------------------------------------------- 4. clima
    A.append("<h2>4. Clima nos países que exportam</h2>")
    A.append(_secao_clima(res, imagens, imagens_puladas))

    # ---------------------------------------------------------- 5. notícias
    A.append("<h2>5. Notícias que movem o comércio</h2>")
    A.append(_secao_noticias(nt))

    # ---------------------------------------------------------- 6. estoques
    A.append("<h2>6. Estoques e balanço (USDA)</h2>")
    A.append(_secao_estoques(est, res.get("estudo") or {}, p))

    # ---------------------------------------------------------- 7. posicionamento
    A.append("<h2>7. Posicionamento dos fundos (CFTC)</h2>")
    if cot is not None:
        g = _seguro(grafico_cot, cot)
        if g:
            A.append(f"<img class='chart' src='{g}' alt='Managed money em % do open interest, 5 anos'/>")
    A.append("<p class='sub'>Managed money em trigo de Chicago (CFTC, disaggregated, só futuros). No score, fundos muito "
             "vendidos e vendendo forte são sinal de alta: a recompra costuma vir depois. O relatório de terça sai na sexta "
             "depois do fechamento; o score usa o da semana anterior, como no teste.</p>")

    # ---------------------------------------------------------- 8. evidência
    A.append("<h2>8. Evidência — como o modelo foi testado</h2>")
    A.append(_secao_evidencia(res))

    # ---------------------------------------------------------- 9. risk book
    A.append("<h2>9. Uso no risk book</h2><ol>"
             "<li>Score de direção positivo: viés de compra em recuos intradiários; negativo: viés de venda em repiques; "
             "neutro: sem viés.</li>"
             "<li>Pressão contra a direção (ex.: “repique contra a pressão”) pede alvo curto e stop apertado.</li>"
             "<li>Janelas de notícia: WASDE (por volta do dia 10–12), Crop Progress do USDA (segundas), CFTC (sextas, "
             "depois do fechamento), leilões de Egito/Argélia/Arábia Saudita.</li>"
             "<li>Zerar no fim do dia continua valendo, independente do score.</li></ol>")
    A.append("<div class='foot'>Monitor de Trigo v2 · fontes: Bloomberg (preços), CFTC (posicionamento), "
             "NASA POWER e Open-Meteo (clima), NASA Worldview (imagens), USDA FAS PSD (balanço), Google News (manchetes). "
             "Pesos em pesos_trigo.json; histórico em score_historico.csv; teste em estudo_fatores.py.</div>")
    A.append("</div></body></html>")
    return "\n".join(A)
