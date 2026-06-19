"""tests/test_scenario_probabilities.py — A/B/C 확률 시나리오 (Phase C, 2026-06-13).

검증: study 실현율 기반 P(hold) + sweep qualifier + dominant 라벨 + neutral 미정 처리.
"""
from engine.observe.analysis.scenario_probabilities import compute_zone_scenario_probabilities


def test_orderly_dominant_a_hold():
    # orderly → P(hold)=0.74 > 0.5 → A_hold (sweep 무관)
    r = compute_zone_scenario_probabilities("orderly", sweep_in_path=False)
    assert r["scenario_p_hold"] == 0.74
    assert r["scenario_p_break"] == 0.26
    assert r["scenario_dominant"] == "A_hold"


def test_orderly_a_hold_even_with_sweep():
    r = compute_zone_scenario_probabilities("orderly", sweep_in_path=True)
    assert r["scenario_dominant"] == "A_hold"   # p_hold>0.5 가 우선
    assert r["scenario_sweep"] is True


def test_panic_no_sweep_is_c_break():
    # panic → P(hold)=0.31 < 0.5, 자석 없음 → C_break(깨끗한 붕괴)
    r = compute_zone_scenario_probabilities("panic", sweep_in_path=False)
    assert r["scenario_p_hold"] == 0.31
    assert r["scenario_p_break"] == 0.69
    assert r["scenario_dominant"] == "C_break"


def test_panic_with_sweep_is_b_sweep():
    # panic + 자석 = sweep-reclaim 가능 → B_sweep
    r = compute_zone_scenario_probabilities("panic", sweep_in_path=True)
    assert r["scenario_dominant"] == "B_sweep"
    assert r["scenario_sweep"] is True


def test_neutral_undetermined():
    # neutral → 검증 실현율 없음 → 확률 None, dominant neutral
    r = compute_zone_scenario_probabilities("neutral", sweep_in_path=False)
    assert r["scenario_p_hold"] is None
    assert r["scenario_p_break"] is None
    assert r["scenario_dominant"] == "neutral"


def test_none_character_undetermined():
    r = compute_zone_scenario_probabilities(None, sweep_in_path=True)
    assert r["scenario_dominant"] == "neutral"
    assert r["scenario_sweep"] is True   # sweep 신호는 보존


def test_probs_sum_to_one_when_determined():
    for char in ("orderly", "panic"):
        r = compute_zone_scenario_probabilities(char, sweep_in_path=False)
        assert abs(r["scenario_p_hold"] + r["scenario_p_break"] - 1.0) < 1e-9
