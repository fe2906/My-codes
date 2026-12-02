"""Trava o invariante mais crítico do sistema: default = PAPER."""
from __future__ import annotations

import pytest

from config.environment import (
    CURRENT_ENV,
    ExecutionEnvironment,
    get_environment,
    is_live,
    is_paper,
)


def test_module_default_is_paper():
    assert CURRENT_ENV is ExecutionEnvironment.PAPER
    assert is_paper()
    assert not is_live()


def test_get_environment_without_env_var(monkeypatch):
    monkeypatch.delenv("TRADING_ENV", raising=False)
    assert get_environment() is ExecutionEnvironment.PAPER


def test_get_environment_invalid_value_falls_back_to_paper(monkeypatch):
    monkeypatch.setenv("TRADING_ENV", "PROD")
    assert get_environment() is ExecutionEnvironment.PAPER


def test_get_environment_live_without_tty_refuses(monkeypatch):
    # Sem TTY (cenário CI/serviço) jamais pode ativar LIVE.
    monkeypatch.setenv("TRADING_ENV", "LIVE")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert get_environment() is ExecutionEnvironment.PAPER


@pytest.mark.parametrize("value", ["paper", "PAPER", " Paper "])
def test_get_environment_paper_variants(monkeypatch, value):
    monkeypatch.setenv("TRADING_ENV", value)
    assert get_environment() is ExecutionEnvironment.PAPER
