"""precedence SSOT (engine/execute/execution/position_state.py).

핀: RUNNER/EXHAUSTION/NEUTRAL 경계 — proof_r(0.5)·giveback_cap(0.5) · peak None · 비유한 안전.
ats/tp_downward 의 RUNNER 정의(trend∧fav≥proof∧giveback≤cap)와 일치.
"""
from engine.execute.execution.position_state import (
    EXHAUSTION,
    NEUTRAL,
    RUNNER,
    classify_runner_state,
)


def test_neutral_when_fav_none():
    assert classify_runner_state(None, None, True) == NEUTRAL


def test_neutral_when_below_proof():
    # fav < proof_r(0.5) → 분류 보류.
    assert classify_runner_state(0.3, 0.3, True) == NEUTRAL


def test_runner_trend_low_giveback():
    # fav≥0.5 ∧ trend ∧ giveback(peak−fav)≤0.5 → RUNNER.
    assert classify_runner_state(1.0, 1.4, True) == RUNNER       # giveback 0.4 ≤ 0.5


def test_exhaustion_trend_dead():
    # fav≥0.5 ∧ ¬trend → EXHAUSTION.
    assert classify_runner_state(1.0, 1.2, False) == EXHAUSTION
    assert classify_runner_state(1.0, 1.2, None) == EXHAUSTION   # trend 미상도 RUNNER 아님


def test_exhaustion_big_giveback():
    # fav≥0.5 ∧ trend ∧ giveback>0.5 → EXHAUSTION(되돌림 큼).
    assert classify_runner_state(1.0, 1.7, True) == EXHAUSTION   # giveback 0.7 > 0.5


def test_giveback_boundary_inclusive():
    # giveback == cap(0.5) → RUNNER(≤). 0.51 → EXHAUSTION.
    assert classify_runner_state(1.0, 1.5, True) == RUNNER
    assert classify_runner_state(1.0, 1.51, True) == EXHAUSTION


def test_peak_none_not_runner():
    # peak 미상 → giveback 평가 불가 → RUNNER 확정 불가 → EXHAUSTION(ats 와 동일 보수, Codex S2).
    assert classify_runner_state(1.0, None, True) == EXHAUSTION


def test_proof_boundary():
    # fav == proof_r(0.5) → 분류(≥). trend 면 RUNNER.
    assert classify_runner_state(0.5, 0.5, True) == RUNNER


def test_nonfinite_safe():
    assert classify_runner_state(float("nan"), 1.0, True) == NEUTRAL
    # peak nan/inf → 평가 불가 → EXHAUSTION(보수, ats 일치)
    assert classify_runner_state(1.0, float("inf"), True) == EXHAUSTION


def test_env_override(monkeypatch):
    # 임계 env override — proof 1.0 이면 fav 0.7 은 NEUTRAL.
    monkeypatch.setenv("CRYPTO_ATS_PROOF_R", "1.0")
    assert classify_runner_state(0.7, 0.7, True) == NEUTRAL
    # 명시 param 이 env 보다 우선.
    assert classify_runner_state(0.7, 0.7, True, proof_r=0.5) == RUNNER
