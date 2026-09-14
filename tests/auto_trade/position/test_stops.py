"""Stop CAS (compare-and-set) + monotonic no-retreat clamp (Goal.md §4.2).

``apply_stop_update`` guards the protective stop against two failures at once:
a *stale* manager write (wrong ``position_version``) must never overwrite a fresh
stop, and a proposal that does not actually improve the stop must be a no-op
(churn suppression). The underlying direction correctness stays with the existing
``enforce_no_retreat`` clamp, which this reuses.
"""

from __future__ import annotations

import pytest

from auto_trade.position.stops import (
    StopUpdateOutcome,
    apply_stop_update,
    enforce_no_retreat,
)
from auto_trade.strategies.models import Side


def test_enforce_no_retreat_still_exported_and_unchanged():
    assert enforce_no_retreat(Side.LONG, 100.0, 105.0) == 105.0
    assert enforce_no_retreat(Side.SHORT, 100.0, 95.0) == 95.0


def test_stale_version_is_rejected_without_touching_stop():
    out = apply_stop_update(
        Side.LONG, 100.0, 105.0, position_version=2, expected_position_version=3
    )
    assert isinstance(out, StopUpdateOutcome)
    assert out.accepted is False
    assert out.reason == "stale_version"
    assert out.effective_stop is None


def test_long_improvement_is_accepted():
    out = apply_stop_update(
        Side.LONG, 100.0, 105.0, position_version=3, expected_position_version=3
    )
    assert out.accepted is True
    assert out.effective_stop == pytest.approx(105.0)
    assert out.reason == "accepted"


def test_long_retreat_clamps_to_no_improvement_noop():
    # enforce_no_retreat -> max(100, 95) = 100 == current_stop -> no improvement.
    out = apply_stop_update(
        Side.LONG, 100.0, 95.0, position_version=3, expected_position_version=3
    )
    assert out.accepted is False
    assert out.reason == "no_improvement"
    assert out.effective_stop is None


def test_short_improvement_is_accepted():
    out = apply_stop_update(
        Side.SHORT, 100.0, 95.0, position_version=1, expected_position_version=1
    )
    assert out.accepted is True
    assert out.effective_stop == pytest.approx(95.0)
    assert out.reason == "accepted"


def test_short_retreat_is_no_improvement_noop():
    out = apply_stop_update(
        Side.SHORT, 100.0, 105.0, position_version=1, expected_position_version=1
    )
    assert out.accepted is False
    assert out.reason == "no_improvement"
    assert out.effective_stop is None


def test_equal_proposal_is_no_improvement():
    out = apply_stop_update(
        Side.LONG, 100.0, 100.0, position_version=0, expected_position_version=0
    )
    assert out.accepted is False
    assert out.reason == "no_improvement"


def test_negative_version_raises():
    with pytest.raises(ValueError):
        apply_stop_update(
            Side.LONG, 100.0, 105.0, position_version=-1, expected_position_version=3
        )
    with pytest.raises(ValueError):
        apply_stop_update(
            Side.LONG, 100.0, 105.0, position_version=3, expected_position_version=-1
        )


def test_non_finite_stop_raises_on_matching_version():
    with pytest.raises(ValueError):
        apply_stop_update(
            Side.LONG,
            float("nan"),
            105.0,
            position_version=3,
            expected_position_version=3,
        )
    with pytest.raises(ValueError):
        apply_stop_update(
            Side.LONG,
            100.0,
            float("inf"),
            position_version=3,
            expected_position_version=3,
        )


def test_non_finite_stop_raises_even_on_stale_version():
    # F6: finiteness is validated BEFORE the version compare, so a corrupt stop is a
    # hard error regardless of version — not silently swallowed as "stale_version"
    # (path-independent input validation).
    with pytest.raises(ValueError):
        apply_stop_update(
            Side.LONG,
            float("nan"),
            105.0,
            position_version=2,
            expected_position_version=3,
        )


def test_bool_version_is_rejected():
    # F6: bool is an int subclass; True must not masquerade as version 1.
    with pytest.raises(ValueError):
        apply_stop_update(
            Side.LONG, 100.0, 105.0, position_version=True, expected_position_version=1
        )
    with pytest.raises(ValueError):
        apply_stop_update(
            Side.LONG, 100.0, 105.0, position_version=1, expected_position_version=True
        )
