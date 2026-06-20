"""④-B entry_evidence 결합 + carry 테스트 (record-only, byte-identical).

설계 SSOT = ENTRY_ORDER_REDESIGN.md §1-2. C-slice 신호 de-correlated 결합(effective_breadth) →
record-only carry(_carry→ZoneScenario→Thesis, is_valid/사이징/좌표 미소비).
"""
from __future__ import annotations

from engine.decide.signal.entry_evidence import compute_entry_evidence, _EV_NORM


def test_combine_range_and_strong_gt_weak():
    strong = compute_entry_evidence(
        {"sq_score": 2.0, "zstr_sup_strength": 1.8, "of_state": "absorption",
         "of_state_confidence": 0.9, "scn_pa_route_agrees": True, "scn_pa_confidence": 0.8}, 2.0, "long")
    weak = compute_entry_evidence(
        {"sq_score": 0.3, "of_state": "exhaustion", "of_state_confidence": 0.9,
         "scn_pa_route_agrees": False, "scn_pa_confidence": 0.8}, 0.2, "long")
    assert 0.0 <= weak < strong <= 2.45      # de-correlated 밴드 [0,~2.45], 강함>약함
    assert strong > 1.0 and weak < 0.5


def test_empty_and_failsoft():
    assert compute_entry_evidence({}, 0.0, "long") == 0.0       # 신호 0 → 0
    # conviction 만 있어도 산출
    assert compute_entry_evidence({}, 2.0, "long") > 0.0
    # malformed 값 fail-soft(crash 없음)
    assert compute_entry_evidence({"sq_score": "x", "of_state": "absorption", "of_state_confidence": None},
                                  float("nan"), "long") >= 0.0


def test_side_zstr_selection():
    long_ev = compute_entry_evidence({"zstr_sup_strength": 1.5}, 0.0, "long")   # 지지
    short_ev = compute_entry_evidence({"zstr_res_strength": 1.5}, 0.0, "short")  # 저항
    assert long_ev > 0.0 and short_ev > 0.0
    # long 은 res 무시(side-correct)
    assert compute_entry_evidence({"zstr_res_strength": 1.5}, 0.0, "long") == 0.0


def test_of_favorability_direction():
    # ABSORPTION 우호 > AMBIGUOUS 중립 > EXHAUSTION 역(동일 confidence)
    a = compute_entry_evidence({"of_state": "absorption", "of_state_confidence": 0.8}, 0.0, "long")
    m = compute_entry_evidence({"of_state": "ambiguous", "of_state_confidence": 0.8}, 0.0, "long")
    e = compute_entry_evidence({"of_state": "exhaustion", "of_state_confidence": 0.8}, 0.0, "long")
    assert a > m > e


def test_carry_into_zone_scenario_and_thesis():
    # ZoneScenario 에 entry_evidence 필드 존재 + as_dict 자동영속(record-only)
    from engine.decide.scenario.types import ZoneScenario
    z = ZoneScenario(symbol="X", side="long", engine="E", enqueue_ts="t", target_lo=99.0,
                     target_hi=100.0, atr=1.0, enter1=99.5, structural_sl=98.0, tp=102.0,
                     entry_evidence=1.23)
    assert z.entry_evidence == 1.23
    assert z.as_dict().get("entry_evidence") == 1.23   # 자동 JSON 영속
