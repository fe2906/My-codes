"""OrderRouter — único ponto que conhece a feature flag PAPER/LIVE.

Garantia crítica: o módulo `execution.emsx` só é importado dentro do branch
LIVE. Se o ambiente for PAPER, nenhum bytecode do EMSX é carregado, evitando
qualquer chamada acidental à BLPAPI EMSX.
"""
from __future__ import annotations

from config.environment import ExecutionEnvironment
from execution.base import BaseExecutor, Fill, Order
from execution.paper import PaperExecutor


class OrderRouter:
    def __init__(
        self,
        env: ExecutionEnvironment,
        *,
        live_executor_kwargs: dict | None = None,
    ) -> None:
        """Args:
            env: PAPER ou LIVE.
            live_executor_kwargs: passados ao construtor do `EMSXExecutor`
                quando env=LIVE. Ignorado em PAPER. Chaves comuns: service,
                broker, dry_run, require_arm_file.
        """
        self._env = env
        self.executor: BaseExecutor

        if env is ExecutionEnvironment.PAPER:
            self.executor = PaperExecutor()
        elif env is ExecutionEnvironment.LIVE:
            # Lazy import: nenhum bytecode do EMSX é carregado em PAPER.
            from execution.emsx import EMSXExecutor  # noqa: PLC0415

            self.executor = EMSXExecutor(**(live_executor_kwargs or {}))
        else:
            raise ValueError(f"Ambiente desconhecido: {env!r}")

    @property
    def env(self) -> ExecutionEnvironment:
        return self._env

    def submit(self, order: Order) -> Fill:
        return self.executor.submit_order(order)

    def cancel(self, order_id: str) -> bool:
        return self.executor.cancel_order(order_id)

    def position(self, ticker: str) -> int:
        return self.executor.get_position(ticker)
