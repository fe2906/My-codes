# -*- coding: utf-8 -*-
"""
Arbitragem geografica LigaPokemon (BR) -> revenda na California (EUA).

Logica: comprar carta ING+NM barata na Liga (BRL), revender a um lojista na CA que
paga ~80% do TCGplayer (desagio de ~20%, e eles usam o TCGplayer como referencia).
  liga_usd = liga_brl / cambio
  spread   = 1 - liga_usd / tcg_usd        (o quanto a Liga esta mais barata)
  preco_venda_ca = tcg_usd * (1 - desagio)  (~80% do TCGplayer)
  lucro    = preco_venda_ca - liga_usd
Mostra so onde a Liga esta >= LIGA_SPREAD_MIN (30%) mais barata.

Precos da Liga vem do cache liga_prices (populado por `liga-scan`, que roda na sua
maquina via Playwright). Preferencia por cartas com liquidez la fora (mais negociadas).
"""
from __future__ import annotations

import re
import html
import logging

import numpy as np
import pandas as pd

from . import config, db

log = logging.getLogger("pokequant.arbliga")


def _basename(name: str) -> str:
    """'Charizard ex - 125/197' -> 'Charizard ex' (formato do card param da Liga)."""
    return re.sub(r"\s*-\s*\S+$", "", str(name or "")).strip()


def candidates(fdf=None, n=None) -> list[dict]:
    """Cartas mais liquidas na faixa de revenda, p/ checar preco na Liga."""
    n = n or config.LIGA_MAX_CARDS
    if fdf is None:
        from . import factors
        fdf = factors.add_pred_apprec(factors.build_factor_frame())
    c = fdf[fdf["price_now"].between(config.LIGA_PRICE_MIN_USD,
                                     config.LIGA_PRICE_MAX_USD)].copy()
    c = c.sort_values("recent_obs", ascending=False).head(n)
    return [{"card_id": int(r["card_id"]), "name": _basename(r["name"]),
             "number": r["number"], "tcg_usd": float(r["price_now"])}
            for _, r in c.iterrows()]


LIGA_MAX_AGE_DAYS = getattr(config, "LIGA_MAX_AGE_DAYS", 21)


def _tcg_fallback(card_ids) -> pd.Series:
    """Ultimo market TCGplayer (USD) do price_history p/ cartas ausentes do frame de fatores.
    Mediana entre variantes da data mais recente (proxy estavel)."""
    ids = tuple(int(x) for x in card_ids)
    if not ids:
        return pd.Series(dtype=float)
    ph = f"({','.join('?' * len(ids))})"
    with db.connect() as conn:
        df = pd.read_sql_query(
            f"""SELECT ph.card_id, ph.market FROM price_history ph
                  JOIN (SELECT card_id, MAX(date) md FROM price_history
                         WHERE market>0 AND card_id IN {ph} GROUP BY card_id) x
                    ON ph.card_id=x.card_id AND ph.date=x.md
                 WHERE ph.market>0""", conn, params=ids)
    return df.groupby("card_id")["market"].median() if not df.empty else pd.Series(dtype=float)


def compute(fdf=None) -> pd.DataFrame:
    """Junta o cache da Liga com o preco TCGplayer -> oportunidades de arbitragem."""
    with db.connect() as conn:
        liga = pd.read_sql_query(
            """SELECT l.card_id, l.liga_brl, l.n_listings, l.url, l.snapshot
                 FROM liga_prices l
                 JOIN (SELECT card_id, MAX(snapshot) ms FROM liga_prices
                        WHERE language='ING' AND condition='NM'
                          AND snapshot >= date('now', ?) GROUP BY card_id) m
                   ON l.card_id=m.card_id AND l.snapshot=m.ms
                WHERE l.language='ING' AND l.condition='NM' AND l.liga_brl>0""",
            conn, params=(f"-{LIGA_MAX_AGE_DAYS} days",))
        cat = pd.read_sql_query(
            """SELECT c.card_id, c.name, c.rarity, s.name AS set_name
                 FROM cards c JOIN sets s ON s.set_id=c.set_id""", conn)
    if liga.empty:
        return liga
    # preco TCGplayer (USD): frame de fatores, com fallback p/ ultimo market do banco
    if fdf is None:
        from . import factors
        fdf = factors.build_factor_frame()
    tcg = fdf[["card_id", "price_now"]].rename(columns={"price_now": "tcg_usd"})
    d = liga.merge(tcg, on="card_id", how="left").merge(cat, on="card_id", how="left")
    miss = d["tcg_usd"].isna()
    if miss.any():
        back = _tcg_fallback(d.loc[miss, "card_id"].unique())
        d.loc[miss, "tcg_usd"] = d.loc[miss, "card_id"].map(back).to_numpy()
    d = d[d["tcg_usd"].notna() & (d["tcg_usd"] > 0)].copy()
    if d.empty:
        return d
    d["liga_usd"] = d["liga_brl"] / config.USD_BRL
    d["spread"] = 1 - d["liga_usd"] / d["tcg_usd"]
    d["ca_sell"] = d["tcg_usd"] * (1 - config.CA_DEALER_DISCOUNT)
    d["profit"] = d["ca_sell"] - d["liga_usd"]
    d["margin"] = d["profit"] / d["liga_usd"]
    d = d[d["spread"] >= config.LIGA_SPREAD_MIN]
    return d.sort_values("spread", ascending=False)


# --------------------------------------------------------------------------- #
def render_section(d: pd.DataFrame) -> str:
    if d is None or d.empty:
        return ("""<p class="desc">Sem dados da LigaPokemon ainda (ou nenhuma carta
        ≥30% mais barata que o TCGplayer). Rode na sua máquina:</p>
        <pre class="code">pip install playwright
python -m playwright install chromium
python -m pokequant.main liga-scan --debug --card "Charizard ex" --number 125/197</pre>
        <p class="desc">O <b>--debug</b> salva HTML/screenshot em <code>data/liga_debug/</code>
        para afinarmos o parser (não consigo testar daqui — a Liga bloqueia IP estrangeiro).
        Depois <code>python -m pokequant.main liga-scan</code> varre as cartas líquidas.</p>""")
    tot_liga = d["liga_usd"].sum()
    tot_profit = d["profit"].sum()
    rows = []
    for _, r in d.iterrows():
        url = html.escape(str(r.get("url") or "#"))
        rows.append(f"""<tr>
          <td class="c"><a href="{url}" target="_blank" rel="noopener">{html.escape(str(r['name']))}</a>
            <div class="sub">{html.escape(str(r.get('set_name') or ''))} · {html.escape(str(r.get('rarity') or ''))} · coletado {html.escape(str(r.get('snapshot') or '?'))}</div></td>
          <td class="num">R${r['liga_brl']:,.2f}</td>
          <td class="num">${r['liga_usd']:,.2f}</td>
          <td class="num">${r['tcg_usd']:,.2f}</td>
          <td class="num up"><b>{r['spread']*100:.0f}%</b></td>
          <td class="num">${r['ca_sell']:,.2f}</td>
          <td class="num up"><b>${r['profit']:,.2f}</b><div class="sub">{r['margin']*100:+.0f}%</div></td>
          <td class="num">{int(r['n_listings'])}</td>
        </tr>""")
    return f"""
    <div class="tottot">💰 Comprar todas na Liga: <b>${tot_liga:,.2f}</b>
      (R${tot_liga*config.USD_BRL:,.2f}) · lucro estimado revendendo na CA:
      <b>${tot_profit:,.2f}</b> · {len(d)} cartas</div>
    <p class="desc"><b>Arbitragem BR→CA:</b> comprar ING+NM na Liga e revender a lojista
    na Califórnia (~{(1-config.CA_DEALER_DISCOUNT)*100:.0f}% do TCGplayer). Só cartas
    <b>≥{config.LIGA_SPREAD_MIN*100:.0f}% mais baratas</b> que o TCGplayer (câmbio
    R${config.USD_BRL:.2f}). "Lucro" já desconta o deságio, não custos de viagem/envio/imposto.</p>
    <table><thead><tr><th>Carta</th><th>Liga R$</th><th>Liga US$</th><th>TCGplayer</th>
      <th>+ barato</th><th>Venda CA</th><th>Lucro/carta</th><th>Ofertas</th></tr></thead>
      <tbody>{''.join(rows)}</tbody></table>
    <p class="desc" style="margin-top:8px"><b>Cautela:</b> preço da Liga = menor oferta
    ING/NM (confira condição real e vendedor); não inclui frete Liga, bagagem, câmbio de
    cartão nem impostos. Carta inglesa no BR costuma custar MAIS que nos EUA — as que
    aparecem aqui são exceções mal precificadas.</p>"""
