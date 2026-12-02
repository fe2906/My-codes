"""Backtester event-driven básico (Fase 1).

Loop:
1. Carrega bars do range via HistoricalLoader (cache absorve o que já foi pedido).
2. Em ordem cronológica, publica cada `Bar` no `MarketDataBus` interno.
3. Despacha `Bar` para cada estratégia → eventual `Signal`.
4. `Signal` + sizer → `Order` ao `PaperExecutor` (execução ao close da barra).
5. Em virada de pregão, FORÇA flatten-at-EOD (invariante day-trade).

Determinismo:
- Bars ordenadas por (ts_open, ticker).
- Estratégias percorridas na ordem em que foram passadas.
- Seed externa não é usada aqui — o motor é puro.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Iterable

from backtest.pnl import PnlTracker
from backtest.result import BacktestResult
from backtest.sizer import FixedContractSizer, PositionSizer
from config.instruments import InstrumentSpec
from config.markets import MarketSpec, default_markets, session_date
from data.ingestion.bus import MarketDataBus
from data.ingestion.feed import BloombergFeed
from data.ingestion.historical import HistoricalLoader
from data.ingestion.types import Bar
from execution.base import Fill, Order, OrderSide, OrderType
from execution.fees import FeeModel, fee_model_from_config
from execution.paper import PaperExecutor
from strategies.base import Signal, SignalType, Strategy, normalize_signals

FLATTEN_STRATEGY_ID = "__flatten_eod__"


@dataclass
class BacktestConfig:
    starting_aum: float
    interval_minutes: int = 1


class Backtester:
    def __init__(
        self,
        feed: BloombergFeed,
        instruments: dict[str, InstrumentSpec],
        strategies: Iterable[Strategy],
        sizer: PositionSizer | None = None,
        cache=None,
        markets: dict[str, MarketSpec] | None = None,
        meta_filter=None,
        tick_loader=None,
        slippage_pts: dict[str, float] | None = None,
    ) -> None:
        self._feed = feed
        self._instruments = dict(instruments)
        self._markets = dict(markets) if markets is not None else default_markets()
        self._strategies: list[Strategy] = list(strategies)
        self._sizer: PositionSizer = sizer or FixedContractSizer(contracts=1)
        self._loader = HistoricalLoader(feed, cache=cache)
        # Slippage em pontos por ticker (BUY paga +slip; SELL recebe -slip).
        # Aplicado em `_submit` antes de criar o Order.
        self._slippage_pts: dict[str, float] = dict(slippage_pts or {})
        # Sizers que consultam preço (VolTarget) precisam do bus INTERNO do
        # engine, não do bus externo recebido no init. `bind_bus` é no-op em
        # sizers que não consultam preço (FixedContract).
        self._meta_filter = meta_filter   # MetaPipeline | None — duck typing
        # `tick_loader` (TickHistoricalLoader | None): quando set, ticks
        # históricos são injetados no bus durante o run — TRADE vira Tick
        # publicado, BID/ASK alimentam reconstrução de TopOfBook, abrindo
        # OBI/VPIN para backtest histórico.
        self._tick_loader = tick_loader

        # Cada instrumento precisa apontar para um market conhecido.
        for ticker, spec in self._instruments.items():
            if spec.market not in self._markets:
                raise KeyError(
                    f"Instrumento {ticker!r} referencia market {spec.market!r} "
                    f"que não está em markets.yaml"
                )

        self._bus = MarketDataBus()
        self._sizer.bind_bus(self._bus)
        self._executor = PaperExecutor()
        self._pnl = PnlTracker(
            point_values={t: spec.point_value for t, spec in self._instruments.items()}
        )
        # Resolve fee model por instrumento: override no spec ganha do
        # default do mercado; ausência de ambos cai em ZeroFeeModel.
        self._fee_models: dict[str, FeeModel] = {}
        for ticker, spec in self._instruments.items():
            cfg = spec.fee_model_config or self._markets[spec.market].default_fee_model_config
            self._fee_models[ticker] = fee_model_from_config(cfg)
        # Lista própria do backtester com timestamps event-driven (do bar),
        # não wall-clock como o executor registra internamente.
        self._fills: list[Fill] = []
        self._emitted: list[Signal] = []

        for s in self._strategies:
            s.bind(self._bus)

    def _session_date_for(self, bar: Bar) -> date:
        spec = self._instruments[bar.ticker]
        market = self._markets[spec.market]
        return session_date(market, bar.ts_open)

    def run(
        self,
        tickers: list[str],
        start: datetime,
        end: datetime,
        config: BacktestConfig,
    ) -> BacktestResult:
        # 1) Carrega bars de todos os tickers e ordena globalmente.
        all_bars: list[Bar] = []
        for ticker in tickers:
            if ticker not in self._instruments:
                raise KeyError(f"{ticker!r} não tem InstrumentSpec configurado")
            all_bars.extend(self._loader.load_range(
                ticker, start, end, config.interval_minutes
            ))
        all_bars.sort(key=lambda b: (b.ts_open, b.ticker))

        if not all_bars:
            return BacktestResult(starting_aum=config.starting_aum)

        # 1b) Carrega ticks (se tick_loader presente) e prepara reconstrução
        # de top-of-book.
        from data.ingestion.types import Tick, TickType
        from backtest.book_reconstructor import TopOfBookReconstructor
        ticks_by_ticker: dict[str, list[Tick]] = {}
        book_reconstructor = None
        if self._tick_loader is not None:
            book_reconstructor = TopOfBookReconstructor(self._bus)
            for ticker in tickers:
                ticks_by_ticker[ticker] = self._tick_loader.load_range(
                    ticker, start, end,
                )

        # 2) Itera cronologicamente; flatten POR MERCADO quando muda o dia
        # local daquele mercado. Multi-mercado: session de B3 pode mudar em
        # timestamp diferente da de Nasdaq, então rastreamos cada uma.
        last_session_per_market: dict[str, date] = {}
        last_close_per_ticker: dict[str, Bar] = {}
        # Índices para "drenar" ticks até o ts do bar corrente.
        tick_idx: dict[str, int] = {t: 0 for t in tickers}

        for bar in all_bars:
            # Drena ticks de TODOS os tickers até o ts do bar corrente.
            if book_reconstructor is not None:
                for tk, tlist in ticks_by_ticker.items():
                    i = tick_idx[tk]
                    while i < len(tlist) and tlist[i].ts <= bar.ts_open:
                        tick = tlist[i]
                        if tick.tick_type is TickType.TRADE:
                            self._bus.publish_tick(tick)
                        else:
                            book_reconstructor.on_tick(tick)
                        i += 1
                    tick_idx[tk] = i
            spec = self._instruments[bar.ticker]
            market_code = spec.market
            session = self._session_date_for(bar)

            prev = last_session_per_market.get(market_code)
            if prev is not None and session != prev:
                self._flatten_session_for_market(market_code, last_close_per_ticker)
                for s in self._strategies:
                    s.on_session_end(prev)
            last_session_per_market[market_code] = session

            # Publica no bus ANTES de chamar estratégia → bus já reflete o bar
            # corrente quando `on_bar` for chamado.
            self._bus.publish_bar(bar)
            last_close_per_ticker[bar.ticker] = bar

            for strategy in self._strategies:
                for signal in normalize_signals(strategy.on_bar(bar)):
                    self._emitted.append(signal)
                    if signal.signal is SignalType.FLAT:
                        self._maybe_flatten_position(signal, bar)
                        continue
                    # Meta-filter (López de Prado): bloqueia entradas com
                    # baixa probabilidade prevista. FLAT já passou acima.
                    if self._meta_filter is not None:
                        prob = self._meta_filter.predict_proba(signal)
                        if prob < self._meta_filter.threshold:
                            continue
                    self._execute_signal(signal, bar)

        # 3) Última sessão de cada mercado também precisa flatten.
        for market_code, session in last_session_per_market.items():
            self._flatten_session_for_market(market_code, last_close_per_ticker)
            for s in self._strategies:
                s.on_session_end(session)

        return BacktestResult(
            fills=list(self._fills),
            emitted_signals=list(self._emitted),
            realized_by_day=self._pnl.realized_by_day,
            realized_by_strategy=self._pnl.realized_by_strategy,
            fees_by_day=self._pnl.fees_by_day,
            fees_by_strategy=self._pnl.fees_by_strategy,
            starting_aum=config.starting_aum,
            final_position=self._executor.current_positions(),
        )

    # ---------- internos ----------
    def _price_for(self, signal: Signal, fallback_bar: Bar) -> float:
        """Preço de referência para uma ordem do `signal.target_ticker`.

        Para estratégias de **pair trading**, o `bar` que disparou `on_bar`
        pode ser de um ticker diferente do signal — usar `bar.close` daria
        preço errado. Resolução: sempre buscar o último bar do ticker do
        signal no bus; cair no `bar.close` apenas se não houver histórico
        (cenário improvável após a primeira sessão de aquecimento).
        """
        if signal.target_ticker == fallback_bar.ticker:
            return fallback_bar.close
        last = self._bus.latest_bar(signal.target_ticker)
        return last.close if last is not None else fallback_bar.close

    def _execute_signal(self, signal: Signal, bar: Bar) -> None:
        ticker = signal.target_ticker
        target = self._sizer.target_position(signal, self._executor.get_position(ticker))
        delta = target - self._executor.get_position(ticker)
        if delta == 0:
            return
        price = self._price_for(signal, bar)
        self._submit(ticker, delta, price, signal.strategy_id, bar.ts_open)

    def _maybe_flatten_position(self, signal: Signal, bar: Bar) -> None:
        ticker = signal.target_ticker
        cur = self._executor.get_position(ticker)
        if cur == 0:
            return
        price = self._price_for(signal, bar)
        self._submit(ticker, -cur, price, signal.strategy_id, bar.ts_open)

    def _flatten_session_for_market(
        self,
        market_code: str,
        last_close_per_ticker: dict[str, Bar],
    ) -> None:
        for ticker, qty in self._executor.current_positions().items():
            if self._instruments[ticker].market != market_code:
                continue
            last_bar = last_close_per_ticker.get(ticker)
            if last_bar is None:
                # Anômalo: posição existe mas nenhuma barra observada.
                continue
            self._submit(ticker, -qty, last_bar.close, FLATTEN_STRATEGY_ID, last_bar.ts_open)

    def _submit(
        self,
        ticker: str,
        delta: int,
        price: float,
        strategy_id: str,
        ts: datetime,
    ) -> None:
        side = OrderSide.BUY if delta > 0 else OrderSide.SELL
        # Slippage em pontos: BUY paga acima da referência; SELL recebe abaixo.
        # Modela cruzar o spread + leve impacto no book.
        slip = self._slippage_pts.get(ticker, 0.0)
        adjusted = price + slip if side is OrderSide.BUY else price - slip
        order = Order(
            ticker=ticker,
            side=side,
            quantity=abs(delta),
            order_type=OrderType.MARKET,
            reference_price=adjusted,
            strategy_id=strategy_id,
        )
        fill = self._executor.submit_order(order)
        # Computa fee aplicável a este fill no fee model do instrumento.
        spec = self._instruments[ticker]
        fee = self._fee_models[ticker].compute_fee(
            qty=fill.quantity, price=fill.price, point_value=spec.point_value,
        )
        # Override timestamp (event-driven, não wall-clock) e injeta fee.
        fill_at_bar = replace(fill, timestamp=ts, fees=fee)
        self._fills.append(fill_at_bar)
        realized_gross, fee_charged = self._pnl.on_fill(fill_at_bar)
        # Sizers online (Kelly): alimenta com pnl net do trade fechado.
        if realized_gross != 0 and hasattr(self._sizer, "on_trade_pnl"):
            self._sizer.on_trade_pnl(realized_gross - fee_charged)
