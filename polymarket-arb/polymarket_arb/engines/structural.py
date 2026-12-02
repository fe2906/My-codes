"""Engine A — arbitragem estrutural risk-free.

Duas formas:

1. Binária intra-mercado: comprar 1 YES + 1 NO do mesmo mercado paga exatamente
   $1 (um dos dois resolve). Se ask(YES) + ask(NO) < $1 => lucro travado.

2. Partição negRisk: num evento com K resultados mutuamente exclusivos e
   exaustivos, comprar 1 share de cada YES paga exatamente $1 (um vence). Se a
   soma dos asks < $1 => lucro travado.

Tudo precificado ANDANDO O BOOK (não o mid): o "lucro" só é real até a
profundidade disponível. Custos (fee, gas) entram no capital_required.
"""

from __future__ import annotations

from dataclasses import dataclass

from polymarket_arb.config import DEFAULT_SETTINGS, Settings
from polymarket_arb.models import (
    Event,
    Leg,
    Market,
    Opportunity,
    OppType,
    OrderBook,
)


@dataclass(frozen=True)
class NearMiss:
    """Diagnóstico: quão perto de arbitragem um mercado/evento chegou.

    `total` é a soma dos melhores asks (YES+NO ou Σ YES_i). < 1.0 => arb.
    `gap` = total - 1.0 (negativo = arbitragem; positivo = quão longe ficou).
    """

    title: str
    kind: str  # "binária" | "partição"
    total: float
    gap: float
    n_legs: int


def _walk_partition(
    books: list[OrderBook],
    *,
    threshold_cost: float,
    max_notional: float,
) -> tuple[float, list[float]]:
    """Constrói "cestas" (1 share de cada perna) enquanto baratas.

    Retorna (total_shares, custo_por_perna). Cada cesta paga $1 garantido.
    """
    n = len(books)
    if n == 0 or any(not bk.asks for bk in books):
        return 0.0, [0.0] * n

    ptr = [0] * n
    rem = [bk.asks[0].size for bk in books]
    leg_cost = [0.0] * n
    total_shares = 0.0

    while True:
        if any(ptr[i] >= len(books[i].asks) for i in range(n)):
            break
        marginal = sum(books[i].asks[ptr[i]].price for i in range(n))
        if marginal >= threshold_cost:
            break

        qty = min(rem[i] for i in range(n))
        spent = sum(leg_cost)
        if marginal > 0:
            room = (max_notional - spent) / marginal
            if room <= 0:
                break
            qty = min(qty, room)
        if qty <= 1e-9:
            break

        for i in range(n):
            leg_cost[i] += qty * books[i].asks[ptr[i]].price
            rem[i] -= qty
            if rem[i] <= 1e-9:
                ptr[i] += 1
                rem[i] = books[i].asks[ptr[i]].size if ptr[i] < len(books[i].asks) else 0.0
        total_shares += qty

    return total_shares, leg_cost


def _make_opportunity(
    *,
    opp_type: OppType,
    title: str,
    leg_specs: list[tuple[str, str, str, OrderBook]],  # (question, token_id, side, book)
    total_shares: float,
    leg_cost: list[float],
    days: float | None,
    settings: Settings,
    risks: list[str],
) -> Opportunity | None:
    if total_shares <= 0:
        return None

    legs: list[Leg] = []
    for (question, token_id, side, _book), cost in zip(leg_specs, leg_cost, strict=True):
        legs.append(
            Leg(
                market_question=question,
                token_id=token_id,
                side=side,
                shares=total_shares,
                vwap=cost / total_shares if total_shares else 0.0,
                cost=cost,
            )
        )

    capital = sum(leg_cost)
    fee = settings.taker_fee * capital
    gas = settings.gas_cost_usd * len(legs)
    capital_required = capital + fee + gas
    guaranteed_payout = total_shares  # exatamente uma perna resolve em $1

    opp = Opportunity(
        type=opp_type,
        title=title,
        legs=legs,
        capital_required=capital_required,
        guaranteed_payout=guaranteed_payout,
        days_to_resolution=days,
        confidence=1.0,
        risks=risks,
    )

    roi = opp.roi
    if roi is None or roi < settings.min_arb_edge:
        return None
    return opp


def find_binary_arb(
    market: Market,
    book_yes: OrderBook,
    book_no: OrderBook,
    settings: Settings = DEFAULT_SETTINGS,
) -> Opportunity | None:
    yes, no = market.yes, market.no
    if yes is None or no is None:
        return None

    threshold = (1.0 - settings.taker_fee) - settings.min_arb_edge
    total_shares, leg_cost = _walk_partition(
        [book_yes, book_no],
        threshold_cost=threshold,
        max_notional=settings.max_basket_notional,
    )
    return _make_opportunity(
        opp_type=OppType.BINARY_UNDERPRICED,
        title=f"{market.question} (YES+NO < $1)",
        leg_specs=[
            (market.question, yes.token_id, "BUY YES", book_yes),
            (market.question, no.token_id, "BUY NO", book_no),
        ],
        total_shares=total_shares,
        leg_cost=leg_cost,
        days=market.days_to_resolution,
        settings=settings,
        risks=["Resolução via UMA optimistic oracle (risco de disputa/critério ambíguo)."],
    )


def find_negrisk_partition_arb(
    event: Event,
    books: dict[str, OrderBook],
    settings: Settings = DEFAULT_SETTINGS,
) -> Opportunity | None:
    if not event.neg_risk or len(event.markets) < 2:
        return None

    leg_specs: list[tuple[str, str, str, OrderBook]] = []
    has_other = False
    for m in event.markets:
        if m.closed:
            continue
        if "other" in m.question.lower():
            has_other = True
        yes = m.yes
        if yes is None or not yes.token_id:
            return None  # partição incompleta => não dá pra garantir
        book = books.get(yes.token_id)
        if book is None or not book.asks:
            return None
        leg_specs.append((m.question, yes.token_id, "BUY YES", book))

    if len(leg_specs) < 2:
        return None

    threshold = (1.0 - settings.taker_fee) - settings.min_arb_edge
    total_shares, leg_cost = _walk_partition(
        [spec[3] for spec in leg_specs],
        threshold_cost=threshold,
        max_notional=settings.max_basket_notional,
    )

    risks = ["Resolução via UMA optimistic oracle (risco de disputa/critério ambíguo)."]
    if not has_other:
        risks.append(
            "Partição sem outcome 'Other' explícito: se nenhum listado vencer "
            "(cancelamento/'campo' não coberto), todos YES resolvem No e o payout cai."
        )

    return _make_opportunity(
        opp_type=OppType.NEGRISK_PARTITION,
        title=f"{event.title} — partição negRisk ({len(leg_specs)} resultados)",
        leg_specs=leg_specs,
        total_shares=total_shares,
        leg_cost=leg_cost,
        days=event.markets[0].days_to_resolution if event.markets else None,
        settings=settings,
        risks=risks,
    )


def required_token_ids(events: list[Event]) -> list[str]:
    """Todos os token ids necessários para o scan estrutural (YES e NO)."""
    ids: set[str] = set()
    for ev in events:
        for m in ev.markets:
            for o in m.outcomes:
                if o.token_id:
                    ids.add(o.token_id)
    return list(ids)


def scan_structural(
    events: list[Event],
    books: dict[str, OrderBook],
    settings: Settings = DEFAULT_SETTINGS,
) -> list[Opportunity]:
    """Roda Engine A sobre todos os eventos/mercados com books já carregados."""
    opps: list[Opportunity] = []

    for ev in events:
        partition = find_negrisk_partition_arb(ev, books, settings)
        if partition is not None:
            opps.append(partition)

        for m in ev.markets:
            if m.closed:
                continue
            yes, no = m.yes, m.no
            if yes is None or no is None:
                continue
            book_yes = books.get(yes.token_id)
            book_no = books.get(no.token_id)
            if book_yes is None or book_no is None:
                continue
            binary = find_binary_arb(m, book_yes, book_no, settings)
            if binary is not None:
                opps.append(binary)

    return opps


def near_misses(
    events: list[Event],
    books: dict[str, OrderBook],
    *,
    top: int = 10,
) -> list[NearMiss]:
    """Mercados/eventos mais PRÓXIMOS de arbitragem (menor soma de asks).

    Diagnóstico de transparência: mostra que o scan rodou e onde o book está
    mais apertado, mesmo quando não há arbitragem lucrativa.
    """
    out: list[NearMiss] = []

    for ev in events:
        # partição negRisk
        if ev.neg_risk and len(ev.markets) >= 2:
            asks: list[float] = []
            ok = True
            for m in ev.markets:
                if m.closed:
                    continue
                yes = m.yes
                book = books.get(yes.token_id) if yes else None
                if book is None or book.best_ask is None:
                    ok = False
                    break
                asks.append(book.best_ask)
            if ok and len(asks) >= 2:
                total = sum(asks)
                out.append(
                    NearMiss(
                        title=ev.title,
                        kind="partição",
                        total=total,
                        gap=total - 1.0,
                        n_legs=len(asks),
                    )
                )

        # binária por mercado
        for m in ev.markets:
            if m.closed:
                continue
            yes, no = m.yes, m.no
            if yes is None or no is None:
                continue
            by, bn = books.get(yes.token_id), books.get(no.token_id)
            if by is None or bn is None or by.best_ask is None or bn.best_ask is None:
                continue
            total = by.best_ask + bn.best_ask
            out.append(
                NearMiss(
                    title=m.question, kind="binária", total=total, gap=total - 1.0, n_legs=2
                )
            )

    out.sort(key=lambda nm: nm.total)
    return out[:top]
