from polymarket_arb.config import Settings
from polymarket_arb.engines.structural import (
    find_binary_arb,
    find_negrisk_partition_arb,
    scan_structural,
)
from polymarket_arb.models import (
    BookLevel,
    Event,
    Market,
    OrderBook,
    OutcomeToken,
)

SETTINGS = Settings(
    taker_fee=0.0,
    gas_cost_usd=0.0,
    min_arb_edge=0.005,
    max_basket_notional=1_000_000.0,
)


def _market(mid: str, yes_tok: str, no_tok: str, *, neg: bool = False) -> Market:
    return Market(
        id=mid,
        question=f"q{mid}",
        condition_id=f"c{mid}",
        slug=f"s{mid}",
        end_date=None,
        liquidity=100_000.0,
        volume=100_000.0,
        neg_risk=neg,
        neg_risk_market_id=None,
        tick_size=0.001,
        min_order_size=5.0,
        outcomes=[
            OutcomeToken(yes_tok, "Yes", 0.5),
            OutcomeToken(no_tok, "No", 0.5),
        ],
        best_bid=None,
        best_ask=None,
        closed=False,
    )


def _book(tok: str, asks: list[tuple[float, float]]) -> OrderBook:
    return OrderBook(token_id=tok, bids=[], asks=[BookLevel(p, s) for p, s in asks])


def test_binary_arb_detected_when_yes_plus_no_below_one() -> None:
    m = _market("1", "Y", "N")
    book_yes = _book("Y", [(0.40, 100)])
    book_no = _book("N", [(0.55, 100)])  # 0.40 + 0.55 = 0.95 < 1
    opp = find_binary_arb(m, book_yes, book_no, SETTINGS)
    assert opp is not None
    # 100 cestas @ custo 0.95 => payout 100, custo 95, lucro 5
    assert abs(opp.capital_required - 95.0) < 1e-6
    assert abs((opp.guaranteed_payout or 0) - 100.0) < 1e-6
    assert opp.net_profit is not None and abs(opp.net_profit - 5.0) < 1e-6


def test_no_binary_arb_when_sum_above_one() -> None:
    m = _market("1", "Y", "N")
    book_yes = _book("Y", [(0.50, 100)])
    book_no = _book("N", [(0.55, 100)])  # 1.05 > 1
    assert find_binary_arb(m, book_yes, book_no, SETTINGS) is None


def test_binary_arb_respects_depth() -> None:
    m = _market("1", "Y", "N")
    # só 10 shares baratas; depois encarece acima de $1
    book_yes = _book("Y", [(0.40, 10), (0.60, 1000)])
    book_no = _book("N", [(0.55, 10), (0.60, 1000)])
    opp = find_binary_arb(m, book_yes, book_no, SETTINGS)
    assert opp is not None
    assert opp.legs[0].shares == 10  # parou na profundidade lucrativa


def test_negrisk_partition_arb() -> None:
    m1 = _market("1", "Y1", "N1", neg=True)
    m2 = _market("2", "Y2", "N2", neg=True)
    m3 = _market("3", "Y3", "N3", neg=True)
    ev = Event(
        id="e",
        ticker="t",
        title="Eleição X",
        slug="s",
        neg_risk=True,
        end_date=None,
        liquidity=1.0,
        volume=1.0,
        markets=[m1, m2, m3],
    )
    books = {
        "Y1": _book("Y1", [(0.30, 100)]),
        "Y2": _book("Y2", [(0.30, 100)]),
        "Y3": _book("Y3", [(0.30, 100)]),  # soma 0.90 < 1
    }
    opp = find_negrisk_partition_arb(ev, books, SETTINGS)
    assert opp is not None
    assert len(opp.legs) == 3
    assert abs(opp.capital_required - 90.0) < 1e-6
    assert opp.net_profit is not None and abs(opp.net_profit - 10.0) < 1e-6
    # sem outcome "Other" => risco de partição incompleta sinalizado
    assert any("Other" in r for r in opp.risks)


def test_scan_structural_end_to_end() -> None:
    m = _market("1", "Y", "N")
    ev = Event(
        id="e",
        ticker="t",
        title="T",
        slug="s",
        neg_risk=False,
        end_date=None,
        liquidity=1.0,
        volume=1.0,
        markets=[m],
    )
    books = {"Y": _book("Y", [(0.40, 100)]), "N": _book("N", [(0.55, 100)])}
    opps = scan_structural([ev], books, SETTINGS)
    assert len(opps) == 1
