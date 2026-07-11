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


_FULL = {"sq_score": 2.45, "zstr_sup_strength": 2.45, "of_state": "absorption",
         "of_state_confidence": 1.0, "scn_pa_route_agrees": True, "scn_pa_confidence": 1.0}
_FULL_WEAK = {"sq_score": 0.0, "zstr_sup_strength": 0.0, "of_state": "exhaustion",
              "of_state_confidence": 1.0, "scn_pa_route_agrees": False, "scn_pa_confidence": 1.0}


def test_tilt_neutral_unchanged():
    # mean_favorability=0.5(중립) → centered 0 → delta 0 → 점수 불변(byte-identical). ambiguous=0.5, conviction 1.225→0.5.
    from engine.decide.signal.entry_evidence import apply_evidence_tilt
    assert apply_evidence_tilt(70, {"of_state": "ambiguous", "of_state_confidence": 0.5}, 1.225, "long") == 70


def test_tilt_strong_up_weak_down_bounded_abs5():
    from engine.decide.signal.entry_evidence import apply_evidence_tilt, _TILT_MAX_PTS
    strong = apply_evidence_tilt(70, _FULL, 2.45, "long")
    weak = apply_evidence_tilt(70, _FULL_WEAK, 0.0, "long")
    assert strong > 70 and weak < 70
    assert strong <= 70 + _TILT_MAX_PTS      # 절대 +5점 상한
    assert weak >= 70 - _TILT_MAX_PTS        # 절대 -5점 하한(veto 아님)


def test_tilt_sparse_shrinks_authority():
    # breadth-shrink: 신호 1개(conviction 단독)는 만(full) breadth 보다 약하게 tilt → sparse 일괄강등 방지(Codex S1).
    from engine.decide.signal.entry_evidence import apply_evidence_tilt
    sparse_weak = apply_evidence_tilt(70, {}, 0.0, "long")          # conviction=0 단독(favorability 0)
    full_weak = apply_evidence_tilt(70, _FULL_WEAK, 0.0, "long")    # 5신호 전부 약함
    # 둘 다 하향이나 sparse 가 덜 내려감(권위 축소)
    assert 70 >= sparse_weak > full_weak


def test_tilt_score_delta_bounded_5():
    # 진짜 불변식: |A' − raw| ≤ 5점(절대). 곱셈 ±15%(80→68=12점, A+→C) 의 다단점프 결함 해소(Codex S1).
    # 등급경계 횡단(cutoff 교차=fire/block) 자체는 의도된 결정변화 — 차단하는 건 *큰* 점프뿐.
    from engine.decide.signal.entry_evidence import apply_evidence_tilt, _TILT_MAX_PTS
    for raw in (40, 55, 60, 68, 70, 72, 78, 80, 82, 95):
        for ctx, conv in ((_FULL, 2.45), (_FULL_WEAK, 0.0), ({"of_state": "ambiguous", "of_state_confidence": 0.8}, 1.0)):
            assert abs(apply_evidence_tilt(raw, ctx, conv, "long") - raw) <= _TILT_MAX_PTS


def test_tilt_empty_and_clamp_and_failsoft():
    from engine.decide.signal.entry_evidence import apply_evidence_tilt
    # 신호 0(conviction None + 빈 ctx) → raw 불변
    assert apply_evidence_tilt(70, {}, None, "long") == 70
    # clamp [0,100]
    assert 0 <= apply_evidence_tilt(99, _FULL, 2.45, "long") <= 100
    # malformed raw → fail-soft(그대로 반환, crash 없음)
    assert apply_evidence_tilt(None, {"of_state": "absorption", "of_state_confidence": 1.0}, 2.0, "long") is None


def test_engine_profile_emits_zstr_strength_via_cluster_ssot():
    """F13 (H-9 producer 측 pin): engine_profile 이 zstr_sup/res_strength 를 ctx 에 emit + cluster SSOT
    (compute_zone_strength/features)로 산출. 이 2필드가 apply_evidence_tilt(위 consumer 테스트)의 order-path
    입력이므로, emit 드롭/키명 변경 시 tilt favorability 가 조용히 소실(H-9 회귀). 소스-레벨 pin —
    _build_decision_context 는 전 TF _srmap 산출이 무거워 emit 코드블록 존재+키명으로 고정(방식 = 소스 grep)."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "engine" / "decide" / "signal"
           / "engine_profile.py").read_text(encoding="utf-8", errors="ignore")
    assert 'ctx[f"zstr_{_side}_strength"]' in src                # 양측(sup/res) emit 키명
    assert "compute_zone_strength" in src and "compute_zone_features" in src  # cluster SSOT 산출 경로
    assert "trade.levels.cluster" in src                         # 승계 SSOT import


def test_carry_into_zone_scenario_and_thesis():
    # ZoneScenario 에 entry_evidence/analysis_score_raw 필드 존재 + as_dict 자동영속
    from trade.strategy.scenario.types import ZoneScenario
    z = ZoneScenario(symbol="X", side="long", engine="E", enqueue_ts="t", target_lo=99.0,
                     target_hi=100.0, atr=1.0, enter1=99.5, structural_sl=98.0, tp=102.0,
                     entry_evidence=1.23, analysis_score=72, analysis_score_raw=68)
    assert z.entry_evidence == 1.23
    assert z.as_dict().get("entry_evidence") == 1.23   # 자동 JSON 영속
    assert z.as_dict().get("analysis_score_raw") == 68  # ④-D′ raw 분리 보존
