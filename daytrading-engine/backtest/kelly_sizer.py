"""KellyFractionalSizer — sizing dinâmico por Kelly fracionário.

Kelly clássico: f* = (p·b - (1-p)) / b
- p: probabilidade de vitória (estimada do histórico recente).
- b: razão win/loss (avg_win / |avg_loss|).
- f*: fração ótima do capital a alocar.

Multiplicamos por `kelly_fraction` (default 0.5) para reduzir volatilidade
e proteger contra erros de estimação. Capamos em `max_fraction` (default
0.25) e em `max_contracts` (default 10) para conservar AUM em runs longos.

Modo de operação:
1. **Antes de N_min trades** (default 20): cai em `min_contracts` (default 1).
2. **Após N_min**: estima p e b da janela rolling, calcula f*, converte
   para nº de contratos via:
       contracts = floor(f * (AUM_atual / nocional_por_contrato))
3. Sinal `confidence` (vindo do Signal) escala o resultado: alta confiança
   usa o Kelly cheio; baixa pode reduzir.

Atualização: o sizer recebe fills do PnlTracker e atualiza estimativa de
p e b incrementalmente. Não vê o realized P&L diretamente — usa apenas
a sequência de wins/losses informada externamente.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from backtest.sizer import PositionSizer
from strategies.base import Signal, SignalType


@dataclass
class KellyState:
    n_trades: int
    win_prob: float | None
    win_loss_ratio: float | None
    f_star: float | None       # fração Kelly bruta
    f_applied: float | None    # após kelly_fraction × confidence × cap


class KellyFractionalSizer(PositionSizer):
    """Sizer baseado em Kelly fracionário com janela rolling de trades."""

    def __init__(
        self,
        *,
        aum_brl: float,
        nocional_por_contrato: float,
        kelly_fraction: float = 0.5,
        max_fraction: float = 0.25,
        max_contracts: int = 10,
        min_contracts: int = 1,
        window_trades: int = 60,
        warmup_trades: int = 20,
    ) -> None:
        if not 0.0 < kelly_fraction <= 1.0:
            raise ValueError("kelly_fraction deve estar em (0, 1]")
        if not 0.0 < max_fraction <= 1.0:
            raise ValueError("max_fraction deve estar em (0, 1]")
        if max_contracts < 1 or min_contracts < 1:
            raise ValueError("max/min contracts devem ser >= 1")
        if window_trades < warmup_trades:
            raise ValueError("window_trades deve ser >= warmup_trades")
        self._aum = float(aum_brl)
        self._notional = float(nocional_por_contrato)
        self._kf = float(kelly_fraction)
        self._max_f = float(max_fraction)
        self._max_c = int(max_contracts)
        self._min_c = int(min_contracts)
        self._window = int(window_trades)
        self._warmup = int(warmup_trades)
        self._results: deque[float] = deque(maxlen=window_trades)

    def update_aum(self, aum: float) -> None:
        self._aum = float(aum)

    def on_trade_pnl(self, pnl_net: float) -> None:
        """Alimenta a janela com o resultado de um trade fechado (em BRL).
        Trades com pnl == 0 são ignorados (não contam como win nem loss)."""
        if pnl_net == 0:
            return
        self._results.append(float(pnl_net))

    def state(self) -> KellyState:
        n = len(self._results)
        if n < self._warmup:
            return KellyState(n_trades=n, win_prob=None,
                              win_loss_ratio=None, f_star=None,
                              f_applied=None)
        wins = [x for x in self._results if x > 0]
        losses = [x for x in self._results if x < 0]
        if not wins or not losses:
            # sem ambos os lados, Kelly indefinido
            return KellyState(n_trades=n, win_prob=None,
                              win_loss_ratio=None, f_star=None,
                              f_applied=None)
        p = len(wins) / n
        avg_w = sum(wins) / len(wins)
        avg_l = abs(sum(losses) / len(losses))
        b = avg_w / avg_l if avg_l > 0 else float("inf")
        # Kelly: f* = (p*b - q) / b com q = 1 - p
        f_star = (p * b - (1 - p)) / b if b > 0 else 0.0
        f_star = max(0.0, f_star)   # se negativo, não opera
        return KellyState(n_trades=n, win_prob=p, win_loss_ratio=b,
                          f_star=f_star, f_applied=None)

    def target_position(self, signal: Signal, current_position: int) -> int:
        if signal.signal is SignalType.FLAT:
            return 0
        s = self.state()
        if s.f_star is None:
            n = self._min_c
        else:
            f = s.f_star * self._kf
            f *= max(0.0, min(1.0, signal.confidence))
            f = min(f, self._max_f)
            if f <= 0:
                return 0
            target_brl = f * self._aum
            n = max(self._min_c, int(math.floor(target_brl / self._notional)))
            n = min(n, self._max_c)
        return n if signal.signal is SignalType.LONG else -n
