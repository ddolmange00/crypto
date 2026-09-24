#!/usr/bin/env python3
"""golden primitive ``stop_no_retreat`` (I30 C70-03) — Arm A no-retreat + position version CAS.

레거시: ``position/stops.py::{enforce_no_retreat, apply_stop_update}`` · ``position/service.py::more_protective_stop``.
실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_stop_no_retreat.py``
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.research.golden_export_harness import (
    capture,
    e8_to_float,
    float_to_e8_exact,
    golden_case,
    run_exporter,
)

PRIMITIVE = "stop_no_retreat"
ENFORCE = "position/stops.py::enforce_no_retreat"
APPLY = "position/stops.py::apply_stop_update"
MORE_PROTECTIVE = "position/service.py::more_protective_stop"

# (case_id, side, current_e8, proposed_e8)
ENFORCE_CASES = (
    ("long_raise_btc", "LONG", 6_400_000_000_000, 6_450_000_000_000),
    ("long_retreat_btc", "LONG", 6_400_000_000_000, 6_350_000_000_000),
    ("long_equal_btc", "LONG", 6_400_000_000_000, 6_400_000_000_000),
    ("long_one_unit_raise", "LONG", 100_000_000, 100_000_001),
    ("long_one_unit_retreat", "LONG", 100_000_001, 100_000_000),
    ("long_raise_xrp", "LONG", 51_230_000, 51_240_000),
    ("short_lower_eth", "SHORT", 320_000_000_000, 315_000_000_000),
    ("short_retreat_eth", "SHORT", 320_000_000_000, 326_000_000_000),
    ("short_equal_eth", "SHORT", 320_000_000_000, 320_000_000_000),
    ("short_one_unit_lower", "SHORT", 100_000_001, 100_000_000),
    ("short_raise_bnb_retreat", "SHORT", 59_010_000_000, 59_010_000_001),
    ("reject_zero_current", "LONG", 0, 100_000_000),
    ("reject_negative_proposed", "SHORT", 100_000_000, -100_000_000),
)

# (case_id, side, current_e8, proposed_e8, position_version, expected_position_version)
APPLY_CASES = (
    ("long_accept", "LONG", 6_400_000_000_000, 6_450_000_000_000, 7, 7),
    ("long_retreat_no_improvement", "LONG", 6_400_000_000_000, 6_350_000_000_000, 7, 7),
    ("long_equal_no_improvement", "LONG", 6_400_000_000_000, 6_400_000_000_000, 7, 7),
    ("short_accept", "SHORT", 320_000_000_000, 315_000_000_000, 3, 3),
    ("short_retreat_no_improvement", "SHORT", 320_000_000_000, 326_000_000_000, 3, 3),
    ("stale_improving_is_rejected", "LONG", 6_400_000_000_000, 6_450_000_000_000, 8, 7),
    ("stale_retreat_is_rejected", "LONG", 6_400_000_000_000, 6_350_000_000_000, 8, 7),
    ("stale_newer_expected", "SHORT", 320_000_000_000, 315_000_000_000, 3, 4),
    ("version_zero_accept", "SHORT", 14_537_000_000, 14_500_000_000, 0, 0),
    ("reject_bad_stop_before_version_check", "LONG", 0, 6_450_000_000_000, 8, 7),
    ("reject_negative_version", "LONG", 6_400_000_000_000, 6_450_000_000_000, -1, -1),
)

# (case_id, side, a_e8 | None, b_e8 | None)
MORE_PROTECTIVE_CASES = (
    ("long_higher_wins", "LONG", 6_400_000_000_000, 6_450_000_000_000),
    ("long_only_a", "LONG", 6_400_000_000_000, None),
    ("long_only_b", "LONG", None, 6_450_000_000_000),
    ("short_lower_wins", "SHORT", 320_000_000_000, 315_000_000_000),
    ("short_only_b", "SHORT", None, 315_000_000_000),
    ("neither", "LONG", None, None),
)


def _stop_e8(value: Optional[float], inputs: List[int]) -> Optional[int]:
    """레거시 stop은 입력 중 하나를 고른다 — e8로 되돌린 값이 입력에 있어야 한다."""
    if value is None:
        return None
    exact = float_to_e8_exact(value)
    if exact not in inputs:
        raise AssertionError(f"selected stop {value!r} is not one of the inputs {inputs}")
    return exact


def build_cases() -> List[Dict[str, object]]:
    from auto_trade.position.service import more_protective_stop
    from auto_trade.position.stops import apply_stop_update, enforce_no_retreat
    from auto_trade.strategies.models import Side

    cases: List[Dict[str, object]] = []
    for case_id, side, current, proposed in ENFORCE_CASES:
        payload = {"side": side, "current_stop_e8": current, "proposed_stop_e8": proposed}
        value, error = capture(
            lambda: enforce_no_retreat(Side[side], e8_to_float(current), e8_to_float(proposed))
        )
        if error:
            cases.append(golden_case(PRIMITIVE, f"enforce_{case_id}", ENFORCE, payload, error, "reject"))
            continue
        expected = {"stop_e8": _stop_e8(value, [current, proposed])}
        cases.append(golden_case(PRIMITIVE, f"enforce_{case_id}", ENFORCE, payload, expected, "exact"))
    for case_id, side, current, proposed, version, expected_version in APPLY_CASES:
        payload = {
            "side": side,
            "current_stop_e8": current,
            "proposed_stop_e8": proposed,
            "position_version": version,
            "expected_position_version": expected_version,
        }
        outcome, error = capture(
            lambda: apply_stop_update(
                Side[side],
                e8_to_float(current),
                e8_to_float(proposed),
                position_version=version,
                expected_position_version=expected_version,
            )
        )
        if error:
            cases.append(golden_case(PRIMITIVE, f"apply_{case_id}", APPLY, payload, error, "reject"))
            continue
        expected = {
            "accepted": outcome.accepted,
            "effective_stop_e8": _stop_e8(outcome.effective_stop, [current, proposed]),
            "reason": outcome.reason,
        }
        cases.append(golden_case(PRIMITIVE, f"apply_{case_id}", APPLY, payload, expected, "exact"))
    for case_id, side, a, b in MORE_PROTECTIVE_CASES:
        payload = {"side": side, "a_stop_e8": a, "b_stop_e8": b}
        value = more_protective_stop(
            Side[side],
            None if a is None else e8_to_float(a),
            None if b is None else e8_to_float(b),
        )
        expected = {"stop_e8": _stop_e8(value, [x for x in (a, b) if x is not None])}
        cases.append(
            golden_case(PRIMITIVE, f"more_protective_{case_id}", MORE_PROTECTIVE, payload, expected, "exact")
        )
    return cases


if __name__ == "__main__":
    raise SystemExit(run_exporter(PRIMITIVE, build_cases))
