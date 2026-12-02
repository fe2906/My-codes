from polymarket_arb.models import BookLevel, Market, OrderBook


def test_market_from_gamma_parses_json_string_fields() -> None:
    raw = {
        "id": "558934",
        "question": "Will Spain win the 2026 FIFA World Cup?",
        "conditionId": "0xabc",
        "slug": "will-spain-win",
        "endDate": "2026-07-20T00:00:00Z",
        "liquidity": "1534819.5868",
        "volume": "32116745.21",
        "negRisk": True,
        "negRiskMarketID": "0xdef",
        "orderPriceMinTickSize": 0.001,
        "orderMinSize": 5,
        "outcomes": '["Yes", "No"]',
        "outcomePrices": '["0.1595", "0.8405"]',
        "clobTokenIds": '["111", "222"]',
        "bestBid": 0.159,
        "bestAsk": 0.16,
        "closed": False,
    }
    m = Market.from_gamma(raw)
    assert len(m.outcomes) == 2
    assert m.yes is not None and m.yes.token_id == "111"
    assert m.no is not None and m.no.token_id == "222"
    assert m.yes.last_price == 0.1595
    assert m.neg_risk is True
    assert m.best_ask == 0.16


def test_orderbook_sorting_and_best() -> None:
    raw = {
        "asset_id": "111",
        "bids": [{"price": "0.10", "size": "100"}, {"price": "0.12", "size": "50"}],
        "asks": [{"price": "0.20", "size": "30"}, {"price": "0.15", "size": "40"}],
    }
    book = OrderBook.from_clob(raw)
    assert book.best_bid == 0.12  # maior bid primeiro
    assert book.best_ask == 0.15  # menor ask primeiro


def test_cost_to_buy_walks_the_book() -> None:
    book = OrderBook(
        token_id="x",
        bids=[],
        asks=[BookLevel(0.10, 100), BookLevel(0.20, 100)],
    )
    fill = book.cost_to_buy(150)
    # 100 @ 0.10 + 50 @ 0.20 = 10 + 10 = 20
    assert fill.shares == 150
    assert abs(fill.cost - 20.0) < 1e-9
    assert fill.fully_filled is True


def test_cost_to_buy_partial_when_depth_insuficiente() -> None:
    book = OrderBook(token_id="x", bids=[], asks=[BookLevel(0.10, 100)])
    fill = book.cost_to_buy(150)
    assert fill.shares == 100
    assert fill.fully_filled is False
