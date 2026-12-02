"""Modelos de domínio + parsing dos payloads da Polymarket.

Os endpoints da Gamma devolvem alguns campos como *strings JSON* aninhadas
(`outcomes`, `outcomePrices`, `clobTokenIds`) — o parsing fica centralizado aqui.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _to_float(raw: Any, default: float = 0.0) -> float:
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _json_list(raw: Any) -> list[Any]:
    """Campos da Gamma vêm como '["Yes","No"]' (string). Normaliza p/ lista."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


@dataclass(frozen=True)
class OutcomeToken:
    """Um lado negociável de um mercado (um token CLOB)."""

    token_id: str
    label: str
    last_price: float  # outcomePrices da Gamma (referência, não execução)


@dataclass(frozen=True)
class Market:
    """Um mercado binário Polymarket (uma pergunta Yes/No)."""

    id: str
    question: str
    condition_id: str
    slug: str
    end_date: datetime | None
    liquidity: float
    volume: float
    neg_risk: bool
    neg_risk_market_id: str | None
    tick_size: float
    min_order_size: float
    outcomes: list[OutcomeToken]
    best_bid: float | None
    best_ask: float | None
    closed: bool
    event_id: str | None = None
    event_title: str | None = None

    @property
    def yes(self) -> OutcomeToken | None:
        for o in self.outcomes:
            if o.label.strip().lower() == "yes":
                return o
        return self.outcomes[0] if self.outcomes else None

    @property
    def no(self) -> OutcomeToken | None:
        for o in self.outcomes:
            if o.label.strip().lower() == "no":
                return o
        return self.outcomes[1] if len(self.outcomes) > 1 else None

    @property
    def days_to_resolution(self) -> float | None:
        if self.end_date is None:
            return None
        delta = self.end_date - datetime.now(UTC)
        return max(delta.total_seconds() / 86_400.0, 0.0)

    @classmethod
    def from_gamma(cls, raw: dict[str, Any], *, event: dict[str, Any] | None = None) -> Market:
        labels = [str(x) for x in _json_list(raw.get("outcomes"))]
        prices = [_to_float(x) for x in _json_list(raw.get("outcomePrices"))]
        token_ids = [str(x) for x in _json_list(raw.get("clobTokenIds"))]
        outcomes: list[OutcomeToken] = []
        for i, label in enumerate(labels):
            token = token_ids[i] if i < len(token_ids) else ""
            price = prices[i] if i < len(prices) else 0.0
            outcomes.append(OutcomeToken(token_id=token, label=label, last_price=price))
        return cls(
            id=str(raw.get("id", "")),
            question=str(raw.get("question", "")),
            condition_id=str(raw.get("conditionId", "")),
            slug=str(raw.get("slug", "")),
            end_date=_parse_dt(raw.get("endDate")),
            liquidity=_to_float(raw.get("liquidity")),
            volume=_to_float(raw.get("volume")),
            neg_risk=bool(raw.get("negRisk", False)),
            neg_risk_market_id=raw.get("negRiskMarketID"),
            tick_size=_to_float(raw.get("orderPriceMinTickSize"), 0.001),
            min_order_size=_to_float(raw.get("orderMinSize"), 5.0),
            outcomes=outcomes,
            best_bid=_to_float(raw["bestBid"]) if raw.get("bestBid") is not None else None,
            best_ask=_to_float(raw["bestAsk"]) if raw.get("bestAsk") is not None else None,
            closed=bool(raw.get("closed", False)),
            event_id=str(event["id"]) if event and event.get("id") else None,
            event_title=str(event["title"]) if event and event.get("title") else None,
        )


@dataclass(frozen=True)
class Event:
    """Grupo de mercados. negRisk => mercados mutuamente exclusivos e (quase) exaustivos."""

    id: str
    ticker: str
    title: str
    slug: str
    neg_risk: bool
    end_date: datetime | None
    liquidity: float
    volume: float
    markets: list[Market]

    @classmethod
    def from_gamma(cls, raw: dict[str, Any]) -> Event:
        markets = [Market.from_gamma(m, event=raw) for m in raw.get("markets", [])]
        return cls(
            id=str(raw.get("id", "")),
            ticker=str(raw.get("ticker", "")),
            title=str(raw.get("title", "")),
            slug=str(raw.get("slug", "")),
            neg_risk=bool(raw.get("negRisk", False)),
            end_date=_parse_dt(raw.get("endDate")),
            liquidity=_to_float(raw.get("liquidity")),
            volume=_to_float(raw.get("volume")),
            markets=markets,
        )


@dataclass(frozen=True)
class BookLevel:
    price: float
    size: float  # em shares (= USDC de payout no vencimento)


@dataclass(frozen=True)
class Fill:
    """Resultado de andar o book consumindo `shares`."""

    shares: float  # quanto conseguiu preencher
    cost: float  # USDC gasto
    vwap: float  # preço médio
    fully_filled: bool


@dataclass(frozen=True)
class OrderBook:
    token_id: str
    bids: list[BookLevel]  # melhor (maior preço) primeiro
    asks: list[BookLevel]  # melhor (menor preço) primeiro

    @property
    def best_ask(self) -> float | None:
        return self.asks[0].price if self.asks else None

    @property
    def best_bid(self) -> float | None:
        return self.bids[0].price if self.bids else None

    def cost_to_buy(self, shares: float) -> Fill:
        """Anda o lado ask comprando `shares`. Captura slippage real."""
        remaining = shares
        cost = 0.0
        for level in self.asks:
            if remaining <= 0:
                break
            take = min(remaining, level.size)
            cost += take * level.price
            remaining -= take
        filled = shares - remaining
        vwap = cost / filled if filled > 0 else 0.0
        return Fill(shares=filled, cost=cost, vwap=vwap, fully_filled=remaining <= 1e-9)

    @classmethod
    def from_clob(cls, raw: dict[str, Any]) -> OrderBook:
        def levels(key: str, *, reverse: bool) -> list[BookLevel]:
            out = [
                BookLevel(price=_to_float(lv.get("price")), size=_to_float(lv.get("size")))
                for lv in raw.get(key, [])
            ]
            out.sort(key=lambda lv: lv.price, reverse=reverse)
            return out

        # Gamma/CLOB devolvem ambos ascendentes; melhor bid = maior, melhor ask = menor.
        return cls(
            token_id=str(raw.get("asset_id", "")),
            bids=levels("bids", reverse=True),
            asks=levels("asks", reverse=False),
        )


class OppType(StrEnum):
    BINARY_UNDERPRICED = "binary_underpriced"  # ask(Yes)+ask(No) < 1
    NEGRISK_PARTITION = "negrisk_partition"  # soma ask(Yes_i) < 1 (exaustivo)
    FAIR_VALUE = "fair_value"  # edge vs estimativa independente


@dataclass(frozen=True)
class Leg:
    """Uma perna executável da oportunidade."""

    market_question: str
    token_id: str
    side: str  # "BUY YES" etc.
    shares: float
    vwap: float
    cost: float


@dataclass
class Opportunity:
    type: OppType
    title: str  # evento/mercado
    legs: list[Leg]
    capital_required: float
    # Arb estrutural:
    guaranteed_payout: float | None = None  # payout mínimo garantido (qualquer resultado)
    # Fair value:
    model_prob: float | None = None
    market_prob: float | None = None
    edge: float | None = None  # model_prob - market_prob
    # Comum:
    days_to_resolution: float | None = None
    confidence: float = 1.0  # 1.0 p/ arb risk-free; <1 p/ fair value
    sources: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    notes: str = ""
    # preenchidos pelo scoring:
    expected_profit_usd: float | None = None  # lucro esperado em USDC (certo p/ arb)
    score: float = 0.0  # chave de ranqueamento (lucro esperado ajustado)

    @property
    def net_profit(self) -> float | None:
        if self.guaranteed_payout is None:
            return None
        return self.guaranteed_payout - self.capital_required

    @property
    def roi(self) -> float | None:
        p = self.net_profit
        if p is None or self.capital_required <= 0:
            return None
        return p / self.capital_required

    @property
    def annualized_roi(self) -> float | None:
        roi = self.roi
        if roi is None or not self.days_to_resolution:
            return roi
        days = max(self.days_to_resolution, 1.0)
        # composto: (1+roi)^(365/days) - 1
        return float((1.0 + roi) ** (365.0 / days) - 1.0)
