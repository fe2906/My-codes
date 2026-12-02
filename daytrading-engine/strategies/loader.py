"""Carrega estratégias de `config/strategies.yaml`.

Cada bloco no yaml vira N instâncias (uma por ticker em `tickers`). O ID
da instância concatena o nome da estratégia com o prefixo do ticker, p. ex.:
`ob_imbalance_v1__WDOA`.

`load_strategies` aceita detectores opcionais (HMM e/ou TDA). Para cada
estratégia que tem `regime_filter.enabled: true` no yaml, o loader monta
o gate apropriado:
- só `hmm_mode` → `RegimeFilter(HMM)`
- só `tda_z_threshold` → `TDAChangePointFilter`
- ambos → `CompositeRegimeFilter([HMM, TDA], composite_mode)`

Se o yaml pede um filtro cujo detector não foi injetado, o loader
falha explícito (RuntimeError).
"""
from __future__ import annotations

from pathlib import Path

import yaml

from features.regime.composite import CompositeRegimeFilter
from features.regime.filter import RegimeFilter
from features.regime.hmm import HMMRegimeDetector
from features.regime.tda_filter import TDAChangePointFilter
from features.tda.change_point import TDARegimeDetector
from strategies.base import Strategy
from strategies.bollinger_rsi import BollingerRSIStrategy
from strategies.fibonacci import FibonacciRetracementStrategy
from strategies.mean_reversion import MeanReversionPairsStrategy
from strategies.ob_imbalance import OrderBookImbalanceStrategy
from strategies.orb import OpenRangeBreakoutStrategy

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "strategies.yaml"


def _instance_id(strategy_name: str, ticker: str) -> str:
    prefix = ticker.split()[0] if ticker else ticker
    return f"{strategy_name}__{prefix}"


def _make_filter(
    params: dict,
    *,
    hmm: HMMRegimeDetector | None,
    tda: TDARegimeDetector | None,
):
    cfg = params.get("regime_filter") or {}
    if not cfg.get("enabled"):
        return None

    gates = []
    hmm_mode = cfg.get("hmm_mode")
    tda_z = cfg.get("tda_z_threshold")

    if hmm_mode:
        if hmm is None:
            raise RuntimeError(
                "strategies.yaml pede regime_filter com hmm_mode mas "
                "nenhum HMMRegimeDetector foi passado a load_strategies()."
            )
        gates.append(RegimeFilter(detector=hmm, mode=hmm_mode))
    if tda_z is not None:
        if tda is None:
            raise RuntimeError(
                "strategies.yaml pede regime_filter com tda_z_threshold mas "
                "nenhum TDARegimeDetector foi passado a load_strategies()."
            )
        gates.append(TDAChangePointFilter(detector=tda, z_threshold=float(tda_z)))

    if not gates:
        return None
    if len(gates) == 1:
        return gates[0]
    return CompositeRegimeFilter(
        filters=gates, mode=cfg.get("composite_mode", "all"),
    )


def _build_ob_imbalance(
    name: str, params: dict, *,
    hmm: HMMRegimeDetector | None, tda: TDARegimeDetector | None,
) -> list[Strategy]:
    out: list[Strategy] = []
    rf = _make_filter(params, hmm=hmm, tda=tda)
    for ticker in params.get("tickers", []):
        out.append(OrderBookImbalanceStrategy(
            ticker=ticker,
            strategy_id=_instance_id(name, ticker),
            obi_long_threshold=float(params["obi_long_threshold"]),
            obi_short_threshold=float(params["obi_short_threshold"]),
            flat_band=float(params["flat_band"]),
            vpin_max_threshold=float(params["vpin_max_threshold"]),
            vpin_bucket_volume=int(params["vpin_bucket_volume"]),
            vpin_window_buckets=int(params["vpin_window_buckets"]),
            vpin_sigma_window=int(params["vpin_sigma_window"]),
            obi_ema_alpha=params.get("obi_ema_alpha"),
            min_holding_bars=int(params.get("min_holding_bars", 0)),
            regime_filter=rf,
        ))
    return out


def _build_mean_reversion_pairs(
    name: str, params: dict, *,
    hmm: HMMRegimeDetector | None, tda: TDARegimeDetector | None,
) -> list[Strategy]:
    rf = _make_filter(params, hmm=hmm, tda=tda)
    return [MeanReversionPairsStrategy(
        ticker_a=params["ticker_a"],
        ticker_b=params["ticker_b"],
        strategy_id=name,
        beta=float(params["beta"]),
        lookback_bars=int(params["lookback_bars"]),
        min_samples=int(params["min_samples"]),
        entry_sigma=float(params["entry_sigma"]),
        exit_sigma=float(params["exit_sigma"]),
        max_half_life_bars=float(params["max_half_life_bars"]),
        beta_window=int(params["beta_window"]) if params.get("beta_window") else None,
        beta_min_samples=int(params.get("beta_min_samples", 20)),
        regime_filter=rf,
    )]


def _build_orb(
    name: str, params: dict, *,
    hmm: HMMRegimeDetector | None, tda: TDARegimeDetector | None,
) -> list[Strategy]:
    out: list[Strategy] = []
    rf = _make_filter(params, hmm=hmm, tda=tda)
    for ticker in params.get("tickers", []):
        out.append(OpenRangeBreakoutStrategy(
            ticker=ticker,
            strategy_id=_instance_id(name, ticker),
            range_minutes=int(params.get("range_minutes", 30)),
            target_multiple=params.get("target_multiple"),
            stop_at_opposite_range=bool(params.get("stop_at_opposite_range", True)),
            max_trades_per_day=int(params.get("max_trades_per_day", 1)),
            regime_filter=rf,
        ))
    return out


def _build_bollinger_rsi(
    name: str, params: dict, *,
    hmm: HMMRegimeDetector | None, tda: TDARegimeDetector | None,
) -> list[Strategy]:
    out: list[Strategy] = []
    rf = _make_filter(params, hmm=hmm, tda=tda)
    for ticker in params.get("tickers", []):
        out.append(BollingerRSIStrategy(
            ticker=ticker,
            strategy_id=_instance_id(name, ticker),
            ma_period=int(params.get("ma_period", 50)),
            bb_std=float(params.get("bb_std", 2.0)),
            rsi_period=int(params.get("rsi_period", 14)),
            rsi_overbought=float(params.get("rsi_overbought", 70.0)),
            rsi_oversold=float(params.get("rsi_oversold", 30.0)),
            rsi_exit_mid=float(params.get("rsi_exit_mid", 50.0)),
            regime_filter=rf,
        ))
    return out


def _build_fibonacci(
    name: str, params: dict, *,
    hmm: HMMRegimeDetector | None, tda: TDARegimeDetector | None,
) -> list[Strategy]:
    out: list[Strategy] = []
    rf = _make_filter(params, hmm=hmm, tda=tda)
    entry_levels_raw = params.get("entry_levels", [0.618, 0.786])
    entry_levels = tuple(float(x) for x in entry_levels_raw)
    for ticker in params.get("tickers", []):
        out.append(FibonacciRetracementStrategy(
            ticker=ticker,
            strategy_id=_instance_id(name, ticker),
            swing_window=int(params.get("swing_window", 60)),
            entry_levels=entry_levels,
            exit_level=float(params.get("exit_level", 0.382)),
            regime_filter=rf,
        ))
    return out


_BUILDERS = {
    "ob_imbalance_v1": _build_ob_imbalance,
    "mean_reversion_win_wdo_v1": _build_mean_reversion_pairs,
    "orb_v1": _build_orb,
    "bollinger_rsi_v1": _build_bollinger_rsi,
    "fibonacci_v1": _build_fibonacci,
}


def load_strategies(
    path: Path | None = None,
    *,
    regime_detector: HMMRegimeDetector | None = None,
    tda_detector: TDARegimeDetector | None = None,
) -> list[Strategy]:
    """`regime_detector` é mantido como kwarg histórico (HMM); o novo
    `tda_detector` complementa o filtro com persistent homology."""
    p = Path(path) if path else DEFAULT_PATH
    with p.open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    out: list[Strategy] = []
    for name, params in raw.items():
        if not isinstance(params, dict):
            continue
        if not params.get("enabled"):
            continue
        # Resolução do builder: campo `type:` no bloco tem precedência
        # (permite múltiplos blocos do mesmo tipo com nomes diferentes,
        # útil quando cada ticker quer params próprios). Sem `type:`,
        # cai no nome exato.
        builder_key = params.get("type") or name
        builder = _BUILDERS.get(builder_key)
        if builder is None:
            raise ValueError(
                f"strategies.yaml: '{name}' está enabled mas builder "
                f"'{builder_key}' não existe. Builders disponíveis: "
                f"{sorted(_BUILDERS)}"
            )
        out.extend(builder(name, params, hmm=regime_detector, tda=tda_detector))
    return out
