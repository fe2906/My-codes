"""Scoring e ranqueamento das oportunidades.

Unidade comum p/ ranquear trilhos diferentes: **lucro esperado em USDC**.

* Arbitragem (risk-free): lucro esperado = lucro garantido (confiança 1.0).
* Fair value (com risco de modelo): dimensiona via Kelly fracionário (limitado e
  escalado pela confiança) e o lucro esperado = stake * EV_por_dólar. O `score`
  multiplica ainda pela confiança, penalizando estimativas fracas.

Assim o Top-N mistura os dois de forma honesta: $1 garantido > $1 só esperado.
"""

from __future__ import annotations

from dataclasses import replace

from polymarket_arb.config import DEFAULT_SETTINGS, Settings
from polymarket_arb.models import Opportunity, OppType


def _kelly_fraction(prob_win: float, entry_price: float) -> float:
    """Kelly p/ comprar 1 share a `entry_price` (paga $1 se vencer).

    odds líquidas b = (1-entry)/entry ; f* = p - (1-p)/b.
    """
    if entry_price <= 0 or entry_price >= 1:
        return 0.0
    b = (1.0 - entry_price) / entry_price
    f = prob_win - (1.0 - prob_win) / b
    return max(f, 0.0)


def _score_fair_value(opp: Opportunity, settings: Settings) -> None:
    if opp.edge is None or opp.model_prob is None or not opp.legs:
        opp.score = 0.0
        return

    entry = opp.legs[0].vwap  # preço de entrada da perna
    # probabilidade de a perna escolhida vencer
    prob_win = opp.model_prob if opp.legs[0].side == "BUY YES" else 1.0 - opp.model_prob

    f = _kelly_fraction(prob_win, entry)
    f = min(f, settings.kelly_fraction_cap) * opp.confidence  # fracionário + confiança
    stake = f * settings.bankroll_usd

    ev_per_dollar = (prob_win - entry) / entry if entry > 0 else 0.0
    expected_profit = stake * ev_per_dollar

    # estima shares e capital p/ exibição
    shares = stake / entry if entry > 0 else 0.0
    opp.legs[0] = replace(opp.legs[0], shares=shares, cost=stake)
    opp.capital_required = stake
    opp.expected_profit_usd = expected_profit
    opp.score = expected_profit * opp.confidence


def _score_arb(opp: Opportunity) -> None:
    profit = opp.net_profit or 0.0
    opp.expected_profit_usd = profit
    opp.score = profit  # confiança 1.0


def rank(opps: list[Opportunity], settings: Settings = DEFAULT_SETTINGS) -> list[Opportunity]:
    for opp in opps:
        if opp.type == OppType.FAIR_VALUE:
            _score_fair_value(opp, settings)
        else:
            _score_arb(opp)
    ranked = [o for o in opps if o.score > 0]
    ranked.sort(key=lambda o: o.score, reverse=True)
    return ranked
