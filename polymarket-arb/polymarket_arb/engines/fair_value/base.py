"""Interface de fair value e comparador de edge.

Backends concretos (Fases 2/3):
* SharpOddsBackend  — de-vig de casa sharp (Pinnacle/Betfair) p/ esportes/política.
* ClaudeCodeBackend — agente de pesquisa via Claude Max headless (`claude -p`)
                      p/ eventos sem mercado de referência (estilo ONPE).

Cada backend recebe um Market e devolve uma estimativa de P(YES) com banda de
incerteza, confiança e fontes. O comparador transforma isso em Opportunity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from polymarket_arb.config import DEFAULT_SETTINGS, Settings
from polymarket_arb.models import Leg, Market, Opportunity, OppType, OrderBook


@dataclass(frozen=True)
class FairValueEstimate:
    """Estimativa independente de P(YES) para um mercado."""

    prob_yes: float  # [0,1]
    low: float  # banda inferior (incerteza)
    high: float  # banda superior
    confidence: float  # [0,1] — quão confiável é a estimativa
    method: str  # "sharp_odds" | "llm_research" | ...
    sources: list[str] = field(default_factory=list)
    rationale: str = ""


class ResearchBackend(Protocol):
    """Produz uma estimativa de fair value para um mercado (ou None se não cobre)."""

    name: str

    def estimate(self, market: Market) -> FairValueEstimate | None: ...


class NullBackend:
    """Backend vazio — não cobre nada. Usado quando Engine B está desligado."""

    name = "null"

    def estimate(self, market: Market) -> FairValueEstimate | None:
        return None


def _market_yes_prob(market: Market, book_yes: OrderBook | None) -> float | None:
    """Preço de execução p/ comprar YES (ask), com fallback p/ bestAsk/last."""
    if book_yes is not None and book_yes.best_ask is not None:
        return book_yes.best_ask
    if market.best_ask is not None:
        return market.best_ask
    yes = market.yes
    return yes.last_price if yes else None


def scan_fair_value(
    markets: list[Market],
    backend: ResearchBackend,
    books: dict[str, OrderBook],
    settings: Settings = DEFAULT_SETTINGS,
) -> list[Opportunity]:
    """Compara estimativa do backend com o preço de mercado e emite valor (+EV)."""
    opps: list[Opportunity] = []

    for m in markets:
        est = backend.estimate(m)
        if est is None:
            continue
        yes = m.yes
        if yes is None:
            continue
        book_yes = books.get(yes.token_id)
        market_prob = _market_yes_prob(m, book_yes)
        if market_prob is None:
            continue

        edge = est.prob_yes - market_prob
        if abs(edge) < settings.min_value_edge:
            continue

        # edge > 0 => YES subprecificado (compra YES); edge < 0 => compra NO
        if edge > 0:
            side, token = "BUY YES", yes.token_id
            entry = market_prob
        else:
            no = m.no
            if no is None:
                continue
            side, token = "BUY NO", no.token_id
            entry = 1.0 - market_prob

        opps.append(
            Opportunity(
                type=OppType.FAIR_VALUE,
                title=m.question,
                legs=[Leg(m.question, token, side, shares=0.0, vwap=entry, cost=0.0)],
                capital_required=0.0,  # sizing (Kelly) entra no scoring
                model_prob=est.prob_yes,
                market_prob=market_prob,
                edge=edge,
                days_to_resolution=m.days_to_resolution,
                confidence=est.confidence,
                sources=list(est.sources),
                risks=[
                    "Risco de MODELO: estimativa independente pode errar. Não é risk-free.",
                    f"Banda de incerteza: [{est.low:.2f}, {est.high:.2f}] via {est.method}.",
                ],
                notes=est.rationale,
            )
        )

    return opps
