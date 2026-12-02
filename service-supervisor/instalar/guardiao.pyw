"""Lançador do guardião para a tarefa agendada (pythonw: sem janela). Acha o pacote pela pasta do projeto,
sem mexer no PYTHONPATH da máquina."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from supervisor_servicos.cli import main  # noqa: E402

raise SystemExit(main(["guardiao"]))
