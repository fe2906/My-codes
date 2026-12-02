"""Triple-Barrier Labeling (López de Prado, 2018).

Para cada signal de entrada (LONG ou SHORT), simulamos a evolução do trade
até **a primeira barreira** ser atingida:

- **TP (profit-take):** `+1` — preço moveu a favor o suficiente.
- **SL (stop-loss):**  `-1` — preço moveu contra o suficiente.
- **Vertical (time-out):** `0` — nenhuma das duas em N bars.

A decisão usa `high` e `low` de cada bar (não só close), porque o intra-bar
pode tocar uma barreira sem que o close mostre. Se ambos high e low cruzam
no mesmo bar, **assumimos SL primeiro** (worst-case conservador — viés
pessimista é preferível em quant para evitar overfitting otimista).

Uso:
    labeler = TripleBarrierLabeler(tp_pct=0.01, sl_pct=0.01, vertical_bars=30)
    labels = labeler.label(signals, bars_by_ticker)

`bars_by_ticker` é dict ticker -> list[Bar] ordenada por `ts_open`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from data.ingestion.types import Bar
from strategies.base import Signal, SignalType


class BarrierHit(str, Enum):
    TP = "tp"
    SL = "sl"
    VERTICAL = "vertical"


@dataclass(frozen=True)
class LabeledSignal:
    signal: Signal
    label: int                 # +1 / -1 / 0
    barrier_hit: BarrierHit
    entry_price: float
    exit_price: float
    entry_ts: datetime
    exit_ts: datetime
    holding_bars: int
    pnl_pct: float             # signed pct return


class TripleBarrierLabeler:
    def __init__(
        self,
        *,
        tp_pct: float = 0.01,
        sl_pct: float = 0.01,
        vertical_bars: int = 30,
        sl_first_on_tie: bool = True,
    ) -> None:
        if tp_pct <= 0 or sl_pct <= 0:
            raise ValueError("tp_pct/sl_pct devem ser positivos (em fração, ex.: 0.01 = 1%)")
        if vertical_bars < 1:
            raise ValueError("vertical_bars deve ser >= 1")
        self._tp = float(tp_pct)
        self._sl = float(sl_pct)
        self._vertical = int(vertical_bars)
        self._sl_first = bool(sl_first_on_tie)

    def label(
        self,
        signals: list[Signal],
        bars_by_ticker: dict[str, list[Bar]],
    ) -> list[LabeledSignal]:
        out: list[LabeledSignal] = []
        for sig in signals:
            if sig.signal is SignalType.FLAT:
                continue   # apenas entradas (LONG/SHORT) são rotuladas
            bars = bars_by_ticker.get(sig.target_ticker)
            if not bars:
                continue
            labeled = self._label_one(sig, bars)
            if labeled is not None:
                out.append(labeled)
        return out

    # ---------- internos ----------
    def _label_one(self, sig: Signal, bars: list[Bar]) -> LabeledSignal | None:
        # Encontra primeiro bar com ts_open >= signal.timestamp.
        entry_idx = self._first_bar_at_or_after(bars, sig.timestamp)
        if entry_idx is None or entry_idx >= len(bars) - 1:
            # Sem bars subsequentes para avaliar.
            return None
        entry_bar = bars[entry_idx]
        entry_price = float(entry_bar.close)
        is_long = sig.signal is SignalType.LONG

        if is_long:
            tp_price = entry_price * (1.0 + self._tp)
            sl_price = entry_price * (1.0 - self._sl)
        else:  # SHORT
            tp_price = entry_price * (1.0 - self._tp)
            sl_price = entry_price * (1.0 + self._sl)

        last_idx = min(entry_idx + self._vertical, len(bars) - 1)
        for i in range(entry_idx + 1, last_idx + 1):
            bar = bars[i]
            tp_hit = bar.high >= tp_price if is_long else bar.low <= tp_price
            sl_hit = bar.low <= sl_price if is_long else bar.high >= sl_price
            if tp_hit and sl_hit:
                # Tie: assume SL primeiro (worst-case) por padrão.
                if self._sl_first:
                    return self._make_labeled(
                        sig, entry_bar, bar, sl_price,
                        BarrierHit.SL, label=-1, holding=i - entry_idx,
                    )
                else:
                    return self._make_labeled(
                        sig, entry_bar, bar, tp_price,
                        BarrierHit.TP, label=+1, holding=i - entry_idx,
                    )
            if tp_hit:
                return self._make_labeled(
                    sig, entry_bar, bar, tp_price,
                    BarrierHit.TP, label=+1, holding=i - entry_idx,
                )
            if sl_hit:
                return self._make_labeled(
                    sig, entry_bar, bar, sl_price,
                    BarrierHit.SL, label=-1, holding=i - entry_idx,
                )

        # Vertical timeout — sai ao close do último bar.
        last_bar = bars[last_idx]
        return self._make_labeled(
            sig, entry_bar, last_bar, float(last_bar.close),
            BarrierHit.VERTICAL, label=0, holding=last_idx - entry_idx,
        )

    @staticmethod
    def _first_bar_at_or_after(bars: list[Bar], ts: datetime) -> int | None:
        for i, b in enumerate(bars):
            if b.ts_open >= ts:
                return i
        return None

    def _make_labeled(
        self, sig: Signal, entry_bar: Bar, exit_bar: Bar,
        exit_price: float, hit: BarrierHit, *, label: int, holding: int,
    ) -> LabeledSignal:
        is_long = sig.signal is SignalType.LONG
        entry = float(entry_bar.close)
        if is_long:
            pnl_pct = (exit_price - entry) / entry
        else:
            pnl_pct = (entry - exit_price) / entry
        return LabeledSignal(
            signal=sig,
            label=label,
            barrier_hit=hit,
            entry_price=entry,
            exit_price=float(exit_price),
            entry_ts=entry_bar.ts_open,
            exit_ts=exit_bar.ts_open,
            holding_bars=holding,
            pnl_pct=pnl_pct,
        )
