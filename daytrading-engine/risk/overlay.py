"""Risk Overlay (Camada 5) — última palavra antes de uma ordem ser executada.

Decisão única: dado um signal (LONG/SHORT/FLAT), o overlay diz se a ordem
**pode passar** (aprovada) ou **não** (bloqueada por algum limite duro).
A trava day-trade é o `FlattenScheduler` (já entregue); aqui ficam as
travas de drawdown, posição máxima, sequência de losses e vol anormal.

Princípios (do briefing):
- Limites duros NÃO são burláveis pelo auto-ajuste do meta-modelo. Mesmo
  que estratégia + meta-modelo concordem, o overlay pode bloquear.
- "Default seguro": qualquer config faltando vira o lado mais conservador.
- Auditável: toda decisão BLOCK gera um motivo legível (no `BlockReason`).

Saída de cada `evaluate(...)`:
- `OverlayDecision.ALLOW` — segue para o executor.
- `OverlayDecision.BLOCK` — descarta o signal; runner loga `reason`.
- `OverlayDecision.FLATTEN_ALL` — reduzir tudo a zero, parar de operar.

O `RiskOverlay` é stateful: acumula P&L diário, vol, sequência de losses
e atualiza ao receber `update_fill(fill, realized_pnl)`. Bus de bars
alimenta o circuit breaker de vol.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum

from config.instruments import InstrumentSpec
from data.ingestion.types import Bar
from execution.base import Fill
from strategies.base import Signal, SignalType


class OverlayDecision(str, Enum):
    ALLOW = "allow"
    BLOCK = "block"
    FLATTEN_ALL = "flatten_all"


@dataclass(frozen=True)
class BlockReason:
    code: str
    detail: str


@dataclass(frozen=True)
class OverlayResult:
    decision: OverlayDecision
    reason: BlockReason | None = None


@dataclass
class RiskLimits:
    """Limites duros do risk overlay. Carregados de risk_limits.yaml.

    Qualquer campo None = limite desativado (mas auditável). Defaults
    do construtor são propositadamente "tudo desativado" para forçar
    configuração explícita no yaml.
    """
    aum_brl: float
    margin_usage_max_pct: float = 1.0
    max_drawdown_daily_pct: float | None = None
    max_position_per_asset: dict[str, int] | None = None
    max_consecutive_losing_trades: int | None = None
    vol_circuit_breaker_window_min: int | None = None
    vol_circuit_breaker_multiplier: float | None = None


class RiskOverlay:
    def __init__(
        self,
        *,
        limits: RiskLimits,
        instruments: dict[str, InstrumentSpec],
        get_position: callable,
    ) -> None:
        self._limits = limits
        self._instruments = dict(instruments)
        self._get_position = get_position

        self._realized_pnl_today: float = 0.0
        self._session_date: date | None = None
        self._consecutive_losses = 0
        self._kill_switched = False
        self._kill_reason: BlockReason | None = None
        # Histórico de retornos por minuto para o circuit breaker de vol,
        # por ticker. Mantido como deque por ticker.
        self._returns: dict[str, deque[float]] = {}
        self._last_close: dict[str, float] = {}

    # ---------- properties ----------
    @property
    def realized_pnl_today(self) -> float:
        return self._realized_pnl_today

    @property
    def consecutive_losses(self) -> int:
        return self._consecutive_losses

    @property
    def is_kill_switched(self) -> bool:
        return self._kill_switched

    @property
    def kill_reason(self) -> BlockReason | None:
        return self._kill_reason

    # ---------- ingest ----------
    def update_fill(self, fill: Fill, realized_pnl: float) -> None:
        """Aplica P&L realizado de um fill. Atualiza drawdown e contador
        de losses consecutivas."""
        self._realized_pnl_today += float(realized_pnl)
        if realized_pnl < 0:
            self._consecutive_losses += 1
        elif realized_pnl > 0:
            self._consecutive_losses = 0
        # P&L = 0 (parcial, fechamento do flatten EOD): não conta como win
        # nem loss para a sequência.

        self._check_drawdown_kill()
        self._check_loss_streak_kill()

    def update_bar(self, bar: Bar) -> None:
        """Alimenta o circuit breaker de vol com retornos por bar."""
        last = self._last_close.get(bar.ticker)
        self._last_close[bar.ticker] = float(bar.close)
        if last is None or last <= 0:
            return
        ret = (float(bar.close) - last) / last
        win = self._limits.vol_circuit_breaker_window_min
        if win is None:
            return
        # Mantém histórico ~6x o window para ter baseline contra a janela
        # recente. Sem isso, "recent" e "all" coincidiriam quando o deque
        # é limitado a `win` apenas.
        buf = self._returns.setdefault(bar.ticker, deque(maxlen=win * 6))
        buf.append(ret)

    def reset_session(self, session: date) -> None:
        """Chamado no virar de pregão (ou boot do dia). Zera P&L diário e
        re-arma kill switches que dependem de janela diária. Streaks
        permanecem (uma sequência de 5 losses não some entre dias por
        decisão padrão)."""
        self._session_date = session
        self._realized_pnl_today = 0.0
        self._kill_switched = False
        self._kill_reason = None
        self._returns.clear()
        self._last_close.clear()

    # ---------- decisão ----------
    def evaluate(self, signal: Signal) -> OverlayResult:
        # FLAT é sempre aprovado — fechar posição é sempre seguro.
        if signal.signal is SignalType.FLAT:
            return OverlayResult(OverlayDecision.ALLOW)

        if self._kill_switched:
            return OverlayResult(OverlayDecision.BLOCK, self._kill_reason)

        # Posição máxima por ativo.
        max_pos = self._max_position_for(signal.target_ticker)
        if max_pos is not None:
            cur = self._get_position(signal.target_ticker)
            if signal.signal is SignalType.LONG and cur >= max_pos:
                return OverlayResult(OverlayDecision.BLOCK, BlockReason(
                    code="max_position",
                    detail=f"long {signal.target_ticker}: pos {cur} >= max {max_pos}",
                ))
            if signal.signal is SignalType.SHORT and cur <= -max_pos:
                return OverlayResult(OverlayDecision.BLOCK, BlockReason(
                    code="max_position",
                    detail=f"short {signal.target_ticker}: pos {cur} <= -max {max_pos}",
                ))

        # Vol anormal: se vol recente > N x vol mediana → bloqueio
        # temporário (não kill switch).
        vol_ratio = self._vol_breaker_ratio(signal.target_ticker)
        if vol_ratio is not None:
            return OverlayResult(OverlayDecision.BLOCK, BlockReason(
                code="vol_circuit_breaker",
                detail=f"{signal.target_ticker}: vol ratio {vol_ratio:.2f} acima do limite",
            ))

        return OverlayResult(OverlayDecision.ALLOW)

    # ---------- internals ----------
    def _max_position_for(self, ticker: str) -> int | None:
        cfg = self._limits.max_position_per_asset
        if not cfg:
            return None
        v = cfg.get(ticker)
        if v is None:
            return None
        return int(v)

    def _check_drawdown_kill(self) -> None:
        max_dd = self._limits.max_drawdown_daily_pct
        if max_dd is None or self._kill_switched:
            return
        loss_pct = -self._realized_pnl_today / max(self._limits.aum_brl, 1e-9)
        if loss_pct >= max_dd:
            self._kill_switched = True
            self._kill_reason = BlockReason(
                code="max_drawdown",
                detail=f"drawdown {loss_pct*100:.2f}% >= limite {max_dd*100:.2f}%",
            )

    def _check_loss_streak_kill(self) -> None:
        max_n = self._limits.max_consecutive_losing_trades
        if max_n is None or self._kill_switched:
            return
        if self._consecutive_losses >= max_n:
            self._kill_switched = True
            self._kill_reason = BlockReason(
                code="loss_streak",
                detail=(f"{self._consecutive_losses} losses consecutivos "
                        f">= limite {max_n}"),
            )

    def _vol_breaker_ratio(self, ticker: str) -> float | None:
        """Retorna ratio se DISPARAR o breaker, None se OK.

        Compara stdev dos retornos da janela mais recente contra a média
        de stdev histórica. Implementação simples para começar — pode-se
        refinar com vol mediana entre janelas distintas.
        """
        mult = self._limits.vol_circuit_breaker_multiplier
        win_min = self._limits.vol_circuit_breaker_window_min
        if mult is None or win_min is None:
            return None
        rets = self._returns.get(ticker)
        if rets is None or len(rets) < max(win_min, 10):
            return None
        # Stdev recente (últimos win_min) vs stdev de toda a sessão.
        recent = list(rets)[-win_min:]
        sigma_recent = _stdev(recent)
        sigma_all = _stdev(list(rets))
        if sigma_all <= 0:
            return None
        ratio = sigma_recent / sigma_all
        if ratio >= mult:
            return ratio
        return None


def _stdev(values: list[float]) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    m = sum(values) / n
    var = sum((x - m) ** 2 for x in values) / n
    return var ** 0.5
