# -*- coding: utf-8 -*-
"""
Arbitragem de gradacao com VALOR ESPERADO (EV), nao so a razao PSA10/raw.

EV de comprar 1 carta raw, graduar e vender:
  EV_venda = P(10)*preco_PSA10 + P(9)*preco_PSA9 + P(<=8)*(preco raw * fator)
  EV_liq   = EV_venda*(1 - taxa_marketplace) - preco_raw - custo_graduacao
  EV_ret   = EV_liq / (preco_raw + custo_graduacao)     # retorno sobre capital

Probabilidade de nota (P10/P9/P<=8): estimada pela MISTURA de vendas fechadas do
eBay por nota (contagens PSA10/9/8/7 do PokemonPriceTracker). Isso e um proxy com
VIES DE SUBMISSAO (gente gradua as copias boas -> superestima P10), entao aplico um
haircut conservador em P10. Filtra dados finos (exige >=3 vendas PSA10) para nao
cair no mismatch/outlier que inflava a razao antes.
"""
from __future__ import annotations

import html
import logging

import numpy as np
import pandas as pd

from . import config, db

log = logging.getLogger("pokequant.grading")

GRADING_COST_USD = 25.0      # PSA bulk (~US$19) + envio ida/volta
MARKETPLACE_FEE = 0.13       # eBay/Cardmarket ~13%
P10_HAIRCUT = 0.75           # corta o vies de submissao no P(nota 10)
MIN_PSA10_SALES = 3          # confiabilidade do preco PSA10
LOWGRADE_RECOVERY = 0.75     # quanto do raw se recupera vendendo nota <=8


def grading_ev(fdf: pd.DataFrame, top=25) -> pd.DataFrame:
    """fdf precisa de: card_id, name, set_name, release_year, url, price_now, recent_obs."""
    with db.connect() as conn:
        g = pd.read_sql_query(
            """SELECT g.card_id, g.grade, g.price, g.sales_count
                 FROM graded_price_history g
                 JOIN (SELECT card_id, grade, MAX(date) md
                         FROM graded_price_history WHERE grader='PSA'
                        GROUP BY card_id, grade) m
                   ON g.card_id=m.card_id AND g.grade=m.grade AND g.date=m.md
                WHERE g.grader='PSA'""", conn)
    if g.empty:
        return g
    g = g[g["grade"].isin([7, 8, 9, 10])]
    piv_p = g.pivot_table(index="card_id", columns="grade", values="price", aggfunc="last")
    piv_c = g.pivot_table(index="card_id", columns="grade", values="sales_count", aggfunc="last")
    piv_p.columns = [f"p{int(c)}" for c in piv_p.columns]
    piv_c.columns = [f"c{int(c)}" for c in piv_c.columns]
    a = fdf.merge(piv_p, left_on="card_id", right_index=True) \
           .merge(piv_c, left_on="card_id", right_index=True)

    for col in ["p10", "p9", "p8", "p7", "c10", "c9", "c8", "c7"]:
        if col not in a.columns:
            a[col] = np.nan
    a = a[(a["p10"] > 0) & (a["price_now"] > 0)]
    # confiabilidade: precisa de vendas PSA10 suficientes
    a = a[a["c10"].fillna(0) >= MIN_PSA10_SALES].copy()
    if a.empty:
        return a

    c10 = a["c10"].fillna(0); c9 = a["c9"].fillna(0)
    c8 = a["c8"].fillna(0) + a["c7"].fillna(0)
    tot = (c10 + c9 + c8).replace(0, np.nan)
    # mistura de mercado + haircut de submissao no P10; renormaliza
    p10 = (c10 / tot) * P10_HAIRCUT
    p9 = c9 / tot
    p8 = 1 - p10 - p9
    p8 = p8.clip(lower=0)
    a["P10"] = p10; a["P9"] = p9; a["P8"] = p8

    psa9 = a["p9"].fillna(a["p10"] * 0.35)          # fallback se sem PSA9
    low_val = a["price_now"] * LOWGRADE_RECOVERY
    ev_sale = p10 * a["p10"] + p9 * psa9 + p8 * low_val
    a["ev_net"] = ev_sale * (1 - MARKETPLACE_FEE) - a["price_now"] - GRADING_COST_USD
    a["ev_ret"] = a["ev_net"] / (a["price_now"] + GRADING_COST_USD)

    # so oportunidades com EV positivo, compraveis e liquidas
    a = a[(a["ev_net"] > 30) & (a["price_now"].between(4, 400))
          & (a["recent_obs"] >= 4)]
    return a.sort_values("ev_ret", ascending=False).head(top)


def render_rows(a: pd.DataFrame) -> str:
    out = []
    for _, r in a.iterrows():
        url = html.escape(str(r.get("url") or "#"))
        yr = int(r["release_year"]) if pd.notna(r.get("release_year")) else "—"
        out.append(f"""<tr>
          <td class="c"><a href="{url}" target="_blank" rel="noopener">{html.escape(str(r['name']))}</a>
            <div class="sub">{html.escape(str(r['set_name']))} · {yr}</div></td>
          <td class="num">${r['price_now']:,.0f}</td>
          <td class="num">${r['p10']:,.0f}</td>
          <td class="num">{r['P10']*100:.0f}%</td>
          <td class="num up"><b>${r['ev_net']:,.0f}</b></td>
          <td class="num up"><b>{r['ev_ret']*100:+.0f}%</b></td>
        </tr>""")
    return "".join(out)


def render_section(a: pd.DataFrame) -> str:
    if a is None or a.empty:
        return ("<p class='desc'>Sem dados PSA10 confiáveis suficientes ainda "
                "(precisa de ≥3 vendas PSA10 por carta; rode mais com PPT ligado).</p>")
    raw_tot = float(a["price_now"].sum())
    ev_tot = float(a["ev_net"].sum())
    total = (f'<div class="tottot">💰 Comprar todas (raw): <b>${raw_tot:,.0f}</b> '
             f'(R${raw_tot*config.USD_BRL:,.0f}) · {len(a)} cartas · '
             f'EV líq. total estimado <b>${ev_tot:,.0f}</b></div>')
    return f"""
    {total}
    <p class="desc"><b>Valor esperado de graduar</b>, não só a razão. EV_líq =
    P(10)·PSA10 + P(9)·PSA9 + P(≤8)·(raw·{LOWGRADE_RECOVERY:.0%}) menos taxa
    ({MARKETPLACE_FEE:.0%}), custo de graduação (${GRADING_COST_USD:.0f}) e o raw.
    P(nota) vem da mistura de vendas do eBay por nota, com haircut de {1-P10_HAIRCUT:.0%}
    no P(10) pelo viés de submissão. Só cartas com ≥{MIN_PSA10_SALES} vendas PSA10.</p>
    <table><thead><tr><th>Carta</th><th>Raw</th><th>PSA10</th><th>P(10) est.</th>
      <th>EV líq.</th><th>EV / capital</th></tr></thead>
      <tbody>{render_rows(a)}</tbody></table>
    <p class="desc" style="margin-top:10px"><b>Risco não capturado:</b> P(10) é do
    mercado (viés de copiar boas), não da SUA carta específica — centralização,
    superfície e bordas mandam. Trate o EV como triagem; inspecione a carta antes.</p>"""
