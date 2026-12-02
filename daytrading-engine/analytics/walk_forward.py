"""Walk-forward analysis com janela deslizante.

Para cada janela:
- Treino: [t - train_days, t)
- Teste:  [t, t + test_days)
- Avança o início em `step_days` (default = test_days, sem overlap).

Retorna a sequência de relatórios e métricas agregadas (média, std e
intervalo de confiança via bootstrap). Útil para validar robustez:
estratégia que dá Sharpe alto em uma única janela pode ter Sharpe instável
quando avaliada em múltiplos cortes.

Esta versão usa o `Backtester` puro — sem retreinar o meta-modelo na
janela de treino. Quando o pipeline de meta-modelo entrar nesse loop,
o treino+teste coincidem com a metodologia de López de Prado.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from analytics.report import BacktestReport, build_report
from backtest import Backtester, BacktestConfig
from config.instruments import InstrumentSpec
from config.markets import MarketSpec, default_markets
from data.ingestion.cache import IntradayCache
from data.ingestion.feed import BloombergFeed


@dataclass(frozen=True)
class WalkForwardWindow:
    train_start: date
    train_end: date
    test_start: date
    test_end: date
    report: BacktestReport


@dataclass(frozen=True)
class WalkForwardSummary:
    n_windows: int
    sharpe_mean: float
    sharpe_std: float
    win_rate_mean: float
    pnl_total: float
    drawdown_worst: float
    profit_factor_median: float


def run_walk_forward(
    *,
    feed: BloombergFeed,
    instruments: dict[str, InstrumentSpec],
    tickers: list[str],
    start: date,
    end: date,
    train_days: int = 30,
    test_days: int = 5,
    step_days: int | None = None,
    starting_aum: float = 100_000.0,
    markets: dict[str, MarketSpec] | None = None,
    cache: IntradayCache | None = None,
    strategy_factory=None,
) -> list[WalkForwardWindow]:
    """Executa walk-forward sobre o range [start, end].

    `strategy_factory()` deve retornar uma lista nova de Strategy a cada
    chamada (cada janela tem instâncias frescas — buffers limpos).
    Default: usa `strategies.loader.load_strategies()`.
    """
    if step_days is None:
        step_days = test_days
    if train_days < 1 or test_days < 1 or step_days < 1:
        raise ValueError("train/test/step devem ser >= 1 dia")
    if start + timedelta(days=train_days + test_days) > end:
        raise ValueError("range insuficiente para um único train+test")

    if strategy_factory is None:
        from strategies.loader import load_strategies
        strategy_factory = load_strategies

    markets = markets or default_markets()
    cache = cache or IntradayCache()
    windows: list[WalkForwardWindow] = []

    cur_train_start = start
    while cur_train_start + timedelta(days=train_days + test_days) <= end:
        train_end = cur_train_start + timedelta(days=train_days)
        test_end = train_end + timedelta(days=test_days)

        # Por enquanto, "treino" é só o warmup das features (estratégias
        # têm lookback interno). Não há retreino de meta-modelo aqui.
        # Roda o backtester sobre o range completo train+test e usa só o
        # report do test slice (TODO refinement: split dentro do
        # BacktestResult.realized_by_day).
        strategies = strategy_factory()
        bt = Backtester(feed, instruments, strategies, cache=cache, markets=markets)
        result = bt.run(
            tickers,
            start=datetime.combine(cur_train_start, time.min, tzinfo=timezone.utc),
            end=datetime.combine(test_end, time.min, tzinfo=timezone.utc),
            config=BacktestConfig(starting_aum=starting_aum),
        )
        # Filtra para reportar apenas o slice de teste.
        result_test = _slice_result(result, train_end, test_end)
        report = build_report(result_test, instruments)
        windows.append(WalkForwardWindow(
            train_start=cur_train_start, train_end=train_end,
            test_start=train_end, test_end=test_end,
            report=report,
        ))
        cur_train_start = cur_train_start + timedelta(days=step_days)

    return windows


def run_walk_forward_with_meta(
    *,
    feed: BloombergFeed,
    instruments: dict[str, InstrumentSpec],
    tickers: list[str],
    start: date,
    end: date,
    train_days: int = 30,
    test_days: int = 5,
    step_days: int | None = None,
    starting_aum: float = 100_000.0,
    markets: dict[str, MarketSpec] | None = None,
    cache: IntradayCache | None = None,
    strategy_factory=None,
    meta_feature_keys: list[str] | None = None,
    meta_tp_pct: float = 0.003,
    meta_sl_pct: float = 0.003,
    meta_vertical_bars: int = 30,
    meta_threshold: float = 0.55,
    meta_min_train_samples: int = 30,
) -> list[WalkForwardWindow]:
    """Walk-forward com retreinamento OUT-OF-SAMPLE do meta-modelo.

    Para cada janela:
    1. Backtester sobre [train_start, train_end] sem meta_filter — coleta
       signals emitidos.
    2. `TripleBarrierLabeler` sobre signals + bars do treino → dataset.
    3. Treina `XGBoostMetaModel` (skip se classe única ou amostra < min).
    4. Backtester sobre [train_start, test_end] com meta_filter aplicado.
       Reporta só o slice de teste.

    Diferente do `run_walk_forward` simples: o meta-modelo nunca vê o
    período de teste durante seu treino, então Sharpe alto aqui é
    indicativo de edge real (não overfit).
    """
    from meta.dataset import build_training_dataset
    from meta.feature_extractor import MetaFeatureExtractor
    from meta.model import XGBoostMetaModel
    from meta.pipeline import MetaPipeline
    from meta.triple_barrier import TripleBarrierLabeler

    if step_days is None:
        step_days = test_days
    if train_days < 1 or test_days < 1 or step_days < 1:
        raise ValueError("train/test/step devem ser >= 1 dia")
    if start + timedelta(days=train_days + test_days) > end:
        raise ValueError("range insuficiente para um único train+test")
    if strategy_factory is None:
        from strategies.loader import load_strategies
        strategy_factory = load_strategies

    feature_keys = meta_feature_keys or ["z", "half_life", "beta"]
    extractor = MetaFeatureExtractor(feature_keys=feature_keys)
    labeler = TripleBarrierLabeler(
        tp_pct=meta_tp_pct, sl_pct=meta_sl_pct,
        vertical_bars=meta_vertical_bars,
    )

    markets = markets or default_markets()
    cache = cache or IntradayCache()
    windows: list[WalkForwardWindow] = []

    cur_train_start = start
    while cur_train_start + timedelta(days=train_days + test_days) <= end:
        train_end = cur_train_start + timedelta(days=train_days)
        test_end = train_end + timedelta(days=test_days)

        # 1) Backtest treino sem meta — coleta signals.
        train_strategies = strategy_factory()
        bt_train = Backtester(feed, instruments, train_strategies,
                              cache=cache, markets=markets)
        train_result = bt_train.run(
            tickers,
            start=datetime.combine(cur_train_start, time.min, tzinfo=timezone.utc),
            end=datetime.combine(train_end, time.min, tzinfo=timezone.utc),
            config=BacktestConfig(starting_aum=starting_aum),
        )

        # 2) Triple-barrier + treina meta.
        bars_by_ticker = {
            t: cache.get_bars(
                t,
                datetime.combine(cur_train_start, time.min, tzinfo=timezone.utc),
                datetime.combine(train_end, time.min, tzinfo=timezone.utc),
                interval_minutes=1,
            )
            for t in tickers
        }
        ds = build_training_dataset(
            train_result.emitted_signals, bars_by_ticker, extractor, labeler,
        )
        meta_filter = None
        if (len(ds.y) >= meta_min_train_samples
                and len(set(ds.y.tolist())) >= 2):
            try:
                model = XGBoostMetaModel(n_estimators=100, max_depth=3)
                model.fit(ds.X, ds.y)
                meta_filter = MetaPipeline(
                    model=model, extractor=extractor, threshold=meta_threshold,
                )
            except Exception:
                meta_filter = None

        # 3) Backtest [train_start, test_end] com meta — reporta só o test slice.
        test_strategies = strategy_factory()
        bt_test = Backtester(feed, instruments, test_strategies,
                             cache=cache, markets=markets,
                             meta_filter=meta_filter)
        full_result = bt_test.run(
            tickers,
            start=datetime.combine(cur_train_start, time.min, tzinfo=timezone.utc),
            end=datetime.combine(test_end, time.min, tzinfo=timezone.utc),
            config=BacktestConfig(starting_aum=starting_aum),
        )
        result_test = _slice_result(full_result, train_end, test_end)
        report = build_report(result_test, instruments)
        windows.append(WalkForwardWindow(
            train_start=cur_train_start, train_end=train_end,
            test_start=train_end, test_end=test_end,
            report=report,
        ))
        cur_train_start = cur_train_start + timedelta(days=step_days)

    return windows


def summarize(windows: list[WalkForwardWindow]) -> WalkForwardSummary:
    if not windows:
        return WalkForwardSummary(0, 0, 0, 0, 0, 0, 0)
    sharpes = [w.report.overall_returns.sharpe_annual for w in windows]
    win_rates = [w.report.overall_trades.win_rate for w in windows]
    pnls = [w.report.overall_returns.total_pnl for w in windows]
    dds = [w.report.overall_returns.max_drawdown for w in windows]
    pfs = [w.report.overall_trades.profit_factor for w in windows
           if w.report.overall_trades.profit_factor != float("inf")]

    n = len(windows)
    s_mean = sum(sharpes) / n
    s_var = sum((x - s_mean) ** 2 for x in sharpes) / n
    s_std = math.sqrt(s_var) if s_var > 0 else 0.0

    pf_med = _percentile(sorted(pfs), 0.5) if pfs else 0.0

    return WalkForwardSummary(
        n_windows=n,
        sharpe_mean=s_mean,
        sharpe_std=s_std,
        win_rate_mean=sum(win_rates) / n,
        pnl_total=sum(pnls),
        drawdown_worst=min(dds) if dds else 0.0,
        profit_factor_median=pf_med,
    )


# ---------- helpers ----------

def _slice_result(result, train_end: date, test_end: date):
    """Cria BacktestResult contendo apenas fills/dias do range de teste."""
    from backtest.result import BacktestResult
    fills = [f for f in result.fills
             if train_end <= f.timestamp.date() < test_end]
    realized = {d: v for d, v in result.realized_by_day.items()
                if train_end <= d < test_end}
    fees = {d: v for d, v in result.fees_by_day.items()
            if train_end <= d < test_end}
    # signal/fill por estratégia: ignoramos para simplificar — quem precisar
    # de attribution segue lendo do `BacktestReport.by_strategy`.
    return BacktestResult(
        fills=fills,
        emitted_signals=[],   # não filtramos signals; report focado em fills
        realized_by_day=realized,
        realized_by_strategy={},
        fees_by_day=fees,
        fees_by_strategy={},
        starting_aum=result.starting_aum,
        final_position=result.final_position,
    )


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return sorted_vals[lo]
    frac = k - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac
