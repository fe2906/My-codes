"""Modelos de custo de transação por mercado.

Convenções:
- Toda fee é positiva (custo). Quem aplica subtrai do realized P&L.
- `compute_fee` recebe valores brutos (qty, price, point_value), não Fill —
  mantém o módulo puro e independente de `execution.base`.
- Resultado em currency local do mercado (BRL para B3, USD para XNAS).
  Conversão para currency da conta vai numa camada acima.

Valores informados pelo Diretor de Risco (memória `project_fee_models`).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class FeeModel(ABC):
    @abstractmethod
    def compute_fee(self, *, qty: int, price: float, point_value: float) -> float: ...


class ZeroFeeModel(FeeModel):
    def compute_fee(self, *, qty: int, price: float, point_value: float) -> float:
        return 0.0


class B3FuturesFeeModel(FeeModel):
    """Mini-contratos B3: corretagem fixa por contrato (WDO=0.12, WIN=0.16)."""

    def __init__(self, brl_per_contract: float) -> None:
        if brl_per_contract < 0:
            raise ValueError("brl_per_contract não pode ser negativo")
        self._fee = float(brl_per_contract)

    def compute_fee(self, *, qty: int, price: float, point_value: float) -> float:
        return self._fee * abs(qty)


class B3EquityFeeModel(FeeModel):
    """Ações BR: percentual do nocional. Default 0.025% (0.50% × 5%)."""

    def __init__(self, pct_of_notional: float) -> None:
        if pct_of_notional < 0:
            raise ValueError("pct_of_notional não pode ser negativo")
        self._pct = float(pct_of_notional)

    def compute_fee(self, *, qty: int, price: float, point_value: float) -> float:
        notional = abs(qty) * price * point_value
        return self._pct * notional


class USEquityFeeModel(FeeModel):
    """Ações US: USD/share com cap em % do nocional (modelo IBKR-like)."""

    def __init__(self, usd_per_share: float, cap_pct_notional: float) -> None:
        if usd_per_share < 0 or cap_pct_notional < 0:
            raise ValueError("parâmetros não podem ser negativos")
        self._per_share = float(usd_per_share)
        self._cap = float(cap_pct_notional)

    def compute_fee(self, *, qty: int, price: float, point_value: float) -> float:
        per_share_total = self._per_share * abs(qty)
        notional = abs(qty) * price * point_value
        return min(per_share_total, self._cap * notional)


def fee_model_from_config(cfg: dict[str, Any] | None) -> FeeModel:
    """Resolve um dict de config em um FeeModel. None → ZeroFeeModel."""
    if cfg is None:
        return ZeroFeeModel()
    type_ = cfg.get("type")
    if type_ == "zero":
        return ZeroFeeModel()
    if type_ == "b3_futures":
        return B3FuturesFeeModel(brl_per_contract=float(cfg["brl_per_contract"]))
    if type_ == "b3_equity":
        return B3EquityFeeModel(pct_of_notional=float(cfg["pct_of_notional"]))
    if type_ == "us_equity":
        return USEquityFeeModel(
            usd_per_share=float(cfg["usd_per_share"]),
            cap_pct_notional=float(cfg["cap_pct_notional"]),
        )
    raise ValueError(f"fee_model type desconhecido: {type_!r}")
