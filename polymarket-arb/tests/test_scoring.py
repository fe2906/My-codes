from polymarket_arb.config import Settings
from polymarket_arb.models import Leg, Opportunity, OppType
from polymarket_arb.scoring import _kelly_fraction, rank

SETTINGS = Settings(bankroll_usd=10_000.0, kelly_fraction_cap=0.25)


def test_kelly_positive_edge() -> None:
    # modelo 60%, entrada 0.50 => aposta positiva
    f = _kelly_fraction(0.60, 0.50)
    assert f > 0


def test_kelly_zero_when_no_edge() -> None:
    # modelo = preço => sem edge => Kelly 0
    f = _kelly_fraction(0.50, 0.50)
    assert abs(f) < 1e-9


def test_rank_orders_by_expected_profit() -> None:
    arb = Opportunity(
        type=OppType.BINARY_UNDERPRICED,
        title="arb",
        legs=[Leg("q", "Y", "BUY YES", 100, 0.40, 40), Leg("q", "N", "BUY NO", 100, 0.55, 55)],
        capital_required=95.0,
        guaranteed_payout=100.0,
    )
    value = Opportunity(
        type=OppType.FAIR_VALUE,
        title="value",
        legs=[Leg("q", "Y", "BUY YES", 0.0, 0.50, 0.0)],
        capital_required=0.0,
        model_prob=0.70,
        market_prob=0.50,
        edge=0.20,
        confidence=0.6,
    )
    ranked = rank([value, arb], SETTINGS)
    assert ranked  # ambos com lucro esperado > 0
    assert all(o.score > 0 for o in ranked)
    # arb tem lucro 5 garantido; value tem lucro esperado dimensionado por Kelly
    assert ranked == sorted(ranked, key=lambda o: o.score, reverse=True)


def test_fair_value_sizing_sets_capital() -> None:
    value = Opportunity(
        type=OppType.FAIR_VALUE,
        title="value",
        legs=[Leg("q", "Y", "BUY YES", 0.0, 0.50, 0.0)],
        capital_required=0.0,
        model_prob=0.70,
        market_prob=0.50,
        edge=0.20,
        confidence=1.0,
    )
    rank([value], SETTINGS)
    assert value.capital_required > 0
    assert value.expected_profit_usd is not None and value.expected_profit_usd > 0
