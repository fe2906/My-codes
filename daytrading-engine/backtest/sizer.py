"""Position sizing primário.

Sizers disponíveis:
- `FixedContractSizer`: tamanho fixo por sinal (debug, smoke tests).
- `VolTargetSignalMultSizer`: combinado vol-target × signal-multiplier
  (capped). Tamanho base por % do AUM em margem; multiplicador por força
  do signal (|z| para mean rev, |obi| para OBI), com cap em 2× para evitar
  fat-tail em regimes ruins.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from strategies.base import Signal, SignalType

if TYPE_CHECKING:
    from config.instruments import InstrumentSpec
    from data.ingestion.bus import MarketDataBus


class PositionSizer(ABC):
    @abstractmethod
    def target_position(self, signal: Signal, current_position: int) -> int:
        """Posição-alvo (signed) que o signal quer atingir."""

    def bind_bus(self, bus: "MarketDataBus") -> None:
        """Hook opcional: backtester chama no boot pra que o sizer use o
        bus interno do engine (não o externo passado no construtor).
        Default no-op para sizers que não consultam bus (ex: FixedContract)."""
        return


class FixedContractSizer(PositionSizer):
    def __init__(self, contracts: int = 1) -> None:
        if contracts <= 0:
            raise ValueError("contracts deve ser positivo")
        self._n = int(contracts)

    def target_position(self, signal: Signal, current_position: int) -> int:
        if signal.signal is SignalType.LONG:
            return self._n
        if signal.signal is SignalType.SHORT:
            return -self._n
        return 0


class VolTargetSignalMultSizer(PositionSizer):
    """Vol-target × signal-multiplier (Method D).

    Tamanho base = (margin_pct_per_trade × AUM) / (preço × point_value × margin_pct_inst).
    Multiplicador (1× a `mult_max`) = função da força do signal:
      - mean_rev: usa |z| (entry em z=2.5 → mult=1; z=4.0 → mult=mult_max)
      - OBI: usa |obi| (entry em |obi|=0.2 → mult=1; |obi|=1.0 → mult=mult_max)
      - outros: mult=1.0

    Se preço atual não disponível (sem bar/book ainda), retorna 0 — não
    opera por falta de dado.
    """

    def __init__(
        self,
        *,
        aum_brl: float,
        instruments: dict[str, "InstrumentSpec"],
        bus: "MarketDataBus",
        margin_pct_per_trade: float = 0.15,
        mult_max: float = 2.0,
        z_entry: float = 2.5,
        z_max: float = 4.0,
        obi_entry: float = 0.2,
        obi_max: float = 1.0,
    ) -> None:
        if aum_brl <= 0:
            raise ValueError("aum_brl deve ser positivo")
        if not 0 < margin_pct_per_trade <= 1:
            raise ValueError("margin_pct_per_trade deve estar em (0, 1]")
        if mult_max < 1.0:
            raise ValueError("mult_max deve ser >= 1.0")
        self._aum = float(aum_brl)
        self._instruments = dict(instruments)
        self._bus = bus
        self._margin_pct = float(margin_pct_per_trade)
        self._mult_max = float(mult_max)
        self._z_entry = float(z_entry)
        self._z_max = float(z_max)
        self._obi_entry = float(obi_entry)
        self._obi_max = float(obi_max)

    def bind_bus(self, bus: "MarketDataBus") -> None:
        self._bus = bus

    def target_position(self, signal: Signal, current_position: int) -> int:
        if signal.signal is SignalType.FLAT:
            return 0
        spec = self._instruments.get(signal.target_ticker)
        if spec is None:
            return 0
        price = self._current_price(signal.target_ticker)
        if price is None or price <= 0:
            return 0
        margin_per_ct = price * spec.point_value * spec.margin_pct_daytrade
        if margin_per_ct <= 0:
            return 0
        target_margin = self._margin_pct * self._aum
        q_base = max(1, int(target_margin / margin_per_ct))
        mult = self._signal_multiplier(signal)
        q_final = max(1, int(round(q_base * mult)))
        sign = 1 if signal.signal is SignalType.LONG else -1
        return sign * q_final

    def _current_price(self, ticker: str) -> float | None:
        bar = self._bus.latest_bar(ticker)
        if bar is not None:
            return float(bar.close)
        tob = self._bus.top_of_book(ticker)
        if tob is not None and tob.mid is not None:
            return float(tob.mid)
        return None

    def _signal_multiplier(self, signal: Signal) -> float:
        feat = signal.features_triggered or {}
        strength = 0.0
        if "z" in feat:
            z = abs(float(feat["z"]))
            if z > self._z_entry:
                span = max(self._z_max - self._z_entry, 1e-9)
                strength = min((z - self._z_entry) / span, 1.0)
        elif "obi" in feat:
            obi = abs(float(feat["obi"]))
            if obi > self._obi_entry:
                span = max(self._obi_max - self._obi_entry, 1e-9)
                strength = min((obi - self._obi_entry) / span, 1.0)
        return 1.0 + strength * (self._mult_max - 1.0)
