"""CompositeRegimeFilter + TDAChangePointFilter."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from features.regime.composite import CompositeRegimeFilter
from features.regime.tda_filter import TDAChangePointFilter
from features.tda.change_point import TDAState


# ---------- TDAChangePointFilter ----------

def test_tda_filter_warmup_blocks():
    det = MagicMock()
    det.current_state.return_value = None
    f = TDAChangePointFilter(detector=det)
    assert f.can_trade("X") is False


def test_tda_filter_low_z_allows():
    det = MagicMock()
    det.current_state.return_value = TDAState(score=1.0, z_score=0.5,
                                                n_samples=80)
    f = TDAChangePointFilter(detector=det, z_threshold=2.0)
    assert f.can_trade("X") is True


def test_tda_filter_high_z_blocks():
    det = MagicMock()
    det.current_state.return_value = TDAState(score=5.0, z_score=3.0,
                                                n_samples=80)
    f = TDAChangePointFilter(detector=det, z_threshold=2.0)
    assert f.can_trade("X") is False


def test_tda_filter_high_negative_z_blocks():
    det = MagicMock()
    det.current_state.return_value = TDAState(score=0.1, z_score=-2.5,
                                                n_samples=80)
    f = TDAChangePointFilter(detector=det, z_threshold=2.0)
    assert f.can_trade("X") is False  # |z| > threshold


def test_tda_filter_invalid_threshold_rejected():
    det = MagicMock()
    with pytest.raises(ValueError):
        TDAChangePointFilter(detector=det, z_threshold=0)


# ---------- CompositeRegimeFilter ----------

def _gate(allowed: bool):
    g = MagicMock()
    g.can_trade.return_value = allowed
    return g


def test_composite_all_passes_when_all_allow():
    f = CompositeRegimeFilter(filters=[_gate(True), _gate(True), _gate(True)])
    assert f.can_trade("X") is True


def test_composite_all_blocks_if_any_blocks():
    f = CompositeRegimeFilter(filters=[_gate(True), _gate(False), _gate(True)])
    assert f.can_trade("X") is False


def test_composite_any_passes_if_one_allows():
    f = CompositeRegimeFilter(filters=[_gate(False), _gate(True), _gate(False)],
                               mode="any")
    assert f.can_trade("X") is True


def test_composite_any_blocks_if_none_allow():
    f = CompositeRegimeFilter(filters=[_gate(False), _gate(False)],
                               mode="any")
    assert f.can_trade("X") is False


def test_composite_empty_passes():
    """Sem filtros, default = passa."""
    f = CompositeRegimeFilter(filters=[])
    assert f.can_trade("X") is True


def test_composite_invalid_mode_rejected():
    with pytest.raises(ValueError):
        CompositeRegimeFilter(filters=[], mode="weird")
