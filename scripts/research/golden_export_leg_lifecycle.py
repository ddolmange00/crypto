#!/usr/bin/env python3
"""golden primitive ``leg_lifecycle`` (I27 C50-06) — Arm A 레그 수명 reducer의 멱등·단조·종결 규칙.

레거시: ``entry/lifecycle.py::{reduce_leg, can_publish_setup_terminal}`` (T06 중복 사건 no-op · T18 종결 뒤 재무장 금지 ·
T20 종결 뒤 늦은 체결 = 보호 대사). 사건은 순서대로 접고, 첫 예외에서 멈춘 위치를 기록한다.
실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_leg_lifecycle.py``
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.research.golden_export_harness import (
    capture,
    datetime_to_us,
    golden_case,
    run_exporter,
    us_to_datetime,
)

PRIMITIVE = "leg_lifecycle"
REDUCE = "entry/lifecycle.py::reduce_leg"
TERMINAL = "entry/lifecycle.py::can_publish_setup_terminal"
T0 = 1_758_758_400_000_000  # 2025-09-25T00:00:00Z (µs)
MIN = 60_000_000

# 사건 = (event_id, kind, revision, occurred_at_us). 기본 scenario/leg = ("s1", "leg1").
Event = Tuple[str, str, int, int]


def _chain(kinds: Sequence[str], *, start_revision: int = 1, start_us: int = T0 + MIN) -> List[Event]:
    return [
        (f"e{start_revision + i}", kind, start_revision + i, start_us + i * MIN)
        for i, kind in enumerate(kinds)
    ]


FILL_PATH = ("approached", "armed", "intent_emitted", "risk_approved", "submission_pending", "order_working")

# (case_id, initial_state, initial_revision, initial_seen, events, overrides)
SEQUENCES = (
    ("happy_path_filled", "waiting", 0, (), _chain(FILL_PATH + ("partial_fill", "partial_fill", "filled")), {}),
    ("direct_fill_from_submission", "waiting", 0, (),
     _chain(("approached", "armed", "intent_emitted", "risk_approved", "submission_pending", "filled")), {}),
    ("duplicate_event_is_noop_before_revision_check", "waiting", 0, (),
     _chain(("approached", "armed")) + [("e1", "approached", 9, T0 + 9 * MIN)], {}),
    ("duplicate_event_is_noop_even_for_other_leg", "armed", 2, ("e1", "e2"),
     [("e2", "armed", 3, T0 + 3 * MIN)], {"event_leg_id": "other-leg"}),
    ("revision_must_advance_by_one", "waiting", 0, (), [("e1", "approached", 2, T0 + MIN)], {}),
    ("revision_cannot_repeat", "approaching", 1, ("e1",), [("e2", "armed", 1, T0 + 2 * MIN)], {}),
    ("time_cannot_regress", "approaching", 1, ("e1",), [("e2", "armed", 2, T0 - MIN)], {}),
    ("event_must_belong_to_leg", "waiting", 0, (), [("e1", "approached", 1, T0 + MIN)],
     {"event_leg_id": "other-leg"}),
    ("invalidated_cannot_rearm", "waiting", 0, (), _chain(("approached", "invalidated", "armed")), {}),
    ("expired_cannot_reapproach", "waiting", 0, (), _chain(("approached", "armed", "expired", "approached")), {}),
    ("late_fill_after_cancel_requires_reconcile", "waiting", 0, (),
     _chain(FILL_PATH + ("cancel_requested", "cancelled", "late_fill")), {}),
    ("late_fill_after_invalidation_requires_reconcile", "waiting", 0, (),
     _chain(("approached", "armed", "invalidated", "late_fill")), {}),
    ("late_fill_after_risk_denied_requires_reconcile", "waiting", 0, (),
     _chain(("approached", "armed", "risk_denied", "late_fill")), {}),
    ("late_fill_while_working_is_illegal", "waiting", 0, (), _chain(FILL_PATH + ("late_fill",)), {}),
    ("partial_fill_keeps_cancel_pending", "waiting", 0, (),
     _chain(FILL_PATH + ("cancel_requested", "partial_fill", "cancelled")), {}),
    ("fill_wins_cancel_race", "waiting", 0, (), _chain(FILL_PATH + ("cancel_requested", "filled")), {}),
    ("cancelled_rung_can_be_retired", "waiting", 0, (),
     _chain(FILL_PATH + ("cancel_requested", "cancelled", "invalidated")), {}),
    ("filled_is_not_invalidatable", "waiting", 0, (), _chain(FILL_PATH + ("filled", "invalidated")), {}),
    ("expired_is_not_reexpirable", "waiting", 0, (), _chain(("approached", "expired", "expired")), {}),
    ("denied_before_intent", "waiting", 0, (), _chain(("risk_denied",)), {}),
    ("rejected_submission", "waiting", 0, (),
     _chain(("approached", "armed", "intent_emitted", "risk_approved", "submission_pending", "rejected")), {}),
    ("zero_revision_event_is_rejected", "waiting", 0, (), [("e0", "approached", 0, T0 + MIN)], {}),
    ("skipped_state_is_illegal", "waiting", 0, (), [("e1", "armed", 1, T0 + MIN)], {}),
)


def _runtime_payload(runtime) -> Dict[str, object]:
    return {
        "state": runtime.state.value,
        "revision": runtime.revision,
        "seen_event_ids": sorted(runtime.seen_event_ids),
        "last_occurred_at_us": datetime_to_us(runtime.last_occurred_at),
    }


def build_cases() -> List[Dict[str, object]]:
    from auto_trade.entry.lifecycle import (
        EntryEvent,
        EntryEventType,
        LegRuntime,
        LegState,
        can_publish_setup_terminal,
        reduce_leg,
    )

    cases: List[Dict[str, object]] = []
    for case_id, state, revision, seen, events, overrides in SEQUENCES:
        event_leg = overrides.get("event_leg_id", "leg1")
        payload = {
            "scenario_id": "s1",
            "leg_id": "leg1",
            "initial": {
                "state": state,
                "revision": revision,
                "seen_event_ids": sorted(seen),
                "last_occurred_at_us": T0,
            },
            "events": [
                {
                    "event_id": event_id,
                    "scenario_id": "s1",
                    "leg_id": event_leg,
                    "kind": kind,
                    "revision": event_revision,
                    "occurred_at_us": at,
                }
                for event_id, kind, event_revision, at in events
            ],
        }
        runtime = LegRuntime(
            scenario_id="s1",
            leg_id="leg1",
            state=LegState(state),
            revision=revision,
            last_occurred_at=us_to_datetime(T0),
            seen_event_ids=frozenset(seen),
        )
        states: List[str] = []
        failure = None
        for index, (event_id, kind, event_revision, at) in enumerate(events):
            current = runtime

            def step():
                event = EntryEvent(
                    event_id=event_id,
                    scenario_id="s1",
                    leg_id=event_leg,
                    kind=EntryEventType(kind),
                    revision=event_revision,
                    occurred_at=us_to_datetime(at),
                )
                return reduce_leg(current, event)

            result, error = capture(step)
            if error:
                failure = dict(error, failed_event_index=index, state_before_error=_runtime_payload(runtime))
                break
            runtime = result
            states.append(runtime.state.value)
        if failure is not None:
            failure["states_before_error"] = states
            cases.append(golden_case(PRIMITIVE, case_id, REDUCE, payload, failure, "reject"))
        else:
            expected = {"states": states, "final": _runtime_payload(runtime)}
            cases.append(golden_case(PRIMITIVE, case_id, REDUCE, payload, expected, "exact"))
    terminal = {state.value: can_publish_setup_terminal(state) for state in LegState}
    cases.append(
        golden_case(
            PRIMITIVE,
            "setup_terminal_publishable_by_state",
            TERMINAL,
            {"states": sorted(terminal)},
            {"publishable": dict(sorted(terminal.items()))},
            "exact",
        )
    )
    return cases


if __name__ == "__main__":
    raise SystemExit(run_exporter(PRIMITIVE, build_cases))
