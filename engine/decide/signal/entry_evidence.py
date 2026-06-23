"""engine/decide/signal/entry_evidence.py — 통합 진입증거 결합 (④-B 산출 + ④-D′ analysis_score 실교체).

④ 진입발주 A→A' 슬라이스 ④-B. 설계 SSOT = ENTRY_ORDER_REDESIGN.md §1-2.

## 왜 (진짜 갭)
②③에서 만든 풍부한 C-slice 품질/결합 신호(C-2 sq_score·C-3 scn_pa·C-4 of_state·③ zstr·D conviction)가
산출·journaling되나 **진입 결정에 미소비** — fire/sizing 은 legacy analysis_score→grade 로 돎(심층조사 2026-06-20).
④-B = 그 신호들을 **단일 de-correlated headline 로 결합**(compute_entry_evidence, 순수). **④-D′(커밋 8c648be)에서
A→A' 실교체**: apply_evidence_tilt 가 이 증거+conviction 을 analysis_score 에 ±5점 가산(fire/grade 결정값 반영).
좌표/born_pct/사이징 직접연결은 불변, 학습귀속=analysis_score_raw 분리. 등급 AUC 검증은 봇ON cohort 후(제일 마지막).

## 결합 (effective_breadth 척추 — compute_conviction 동형, 신규 수학 0)
favorability 정렬 [0,1] 신호(직교 family: 품질·conviction·zone구조·order-flow·price-action)를 group denoise →
`score_abs · √br_eff_from_groups(n,n)` ∈ [0,~2.45](conviction/sq_score 동대역). 각 신호 favorability:
- sq_score/conviction/zstr = 품질↑ → /norm clamp(높을수록 좋음).
- of_state = ABSORPTION 우호(+) / EXHAUSTION 역(−) / AMBIGUOUS 중립, confidence 가중.
- scn_pa = route_agrees(가격행동↔라우팅 일치) 우호 / 불일치 역, confidence 가중.

## 도리 정합
- **compute_entry_evidence = 순수 record**(증거 산출, byte-identical). **apply_evidence_tilt(④-D′)만 analysis_score ±5점 변경** — fire veto(is_valid)/사이징(_compute_combined_mult)/좌표/born_pct 는 직접 안 읽음.
- 결합 척추(effective_breadth) 재사용 = 신규 수학 0. C-1 consensus 는 ctx 밖(candidates 필요) → v1 제외(follow-up).
- 수치(norm/favorability prior)=문헌 prior(0-A, IC-reweightable). 방향=setup 불변(증거=품질, veto 아님).
"""
from __future__ import annotations

import math
import statistics
from typing import Any, List, Mapping, Optional

from engine.observe.analysis.effective_breadth import br_eff_from_groups

_EV_NORM = 2.45        # sq_score/conviction/zstr 의 [0,~2.45] 밴드 → [0,1] 정규화 기준(척추 동대역)


def _finite(v: object, default: float = 0.0) -> float:
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def _norm_band(v: Optional[float]) -> Optional[float]:
    """[0,~2.45] 밴드 신호 → [0,1]. None → None(미present, 재정규화 흡수)."""
    if v is None:
        return None
    return _clamp01(_finite(v) / _EV_NORM)


def _of_favorability(of_state, conf) -> Optional[float]:
    """of_state(C-4) → [0,1] favorability. ABSORPTION 우호↑ / EXHAUSTION 역↓ / AMBIGUOUS 중립. None → None."""
    s = str(of_state or "")
    if not s:
        return None
    c = _clamp01(_finite(conf, 0.0))
    if s == "absorption":
        return _clamp01(0.5 + 0.5 * c)
    if s == "exhaustion":
        return _clamp01(0.5 - 0.5 * c)
    return 0.5   # ambiguous = 중립


def _scn_favorability(route_agrees, conf) -> Optional[float]:
    """scn_pa(C-3) → [0,1] favorability. route_agrees(가격행동↔라우팅 일치) 우호 / 불일치 역. None → None."""
    if route_agrees is None:
        return None
    c = _clamp01(_finite(conf, 0.0))
    return _clamp01(0.5 + 0.5 * c) if bool(route_agrees) else _clamp01(0.5 - 0.5 * c)


def _collect_favorability_signals(
    ctx: Mapping[str, Any], conviction: float, side: str,
    *, include_conviction: bool = True,
) -> List[float]:
    """C-slice favorability [0,1] 신호 수집 (SSOT — compute_entry_evidence/apply_evidence_tilt 공용).

    미present 신호는 제외(honest-cap, 재정규화 흡수). side: long→zstr_sup, short→zstr_res.

    include_conviction (D-4b, 2026-06-23): False 면 conviction 신호 제외. profile-unverified
    엔진(Tier1 OBI/funding/liq, AlBrooks 등 _PROFILE_EXEMPT∖_MEASUREMENT_PROFILES)은 conviction 이
    generic DEFAULT 조건으로 산출돼 신뢰 불가 → 그 엔진의 score tilt 에서 generic conviction 만
    빼고 엔진독립 시장상태(sq/zstr/of/scn)는 보존(전체 tilt skip 은 of_state 등 유효신호까지 버려 과교정).
    """
    s = str(side or "").lower()
    sigs: List[float] = []
    q_sq = _norm_band(ctx.get("sq_score"))                       # C-2 품질
    if q_sq is not None:
        sigs.append(q_sq)
    if include_conviction:
        q_conv = _norm_band(conviction)                         # D conviction (profile-verified 만)
        if q_conv is not None:
            sigs.append(q_conv)
    q_z = _norm_band(ctx.get("zstr_sup_strength" if s == "long" else "zstr_res_strength"))  # ③ zone(side-correct)
    if q_z is not None:
        sigs.append(q_z)
    q_of = _of_favorability(ctx.get("of_state"), ctx.get("of_state_confidence"))  # C-4 order-flow
    if q_of is not None:
        sigs.append(q_of)
    q_scn = _scn_favorability(ctx.get("scn_pa_route_agrees"), ctx.get("scn_pa_confidence"))  # C-3 PA↔라우팅
    if q_scn is not None:
        sigs.append(q_scn)
    return sigs


def compute_entry_evidence(
    ctx: Mapping[str, Any], conviction: float, side: str,
    *, include_conviction: bool = True,
) -> float:
    """ctx C-slice 신호 + conviction → 단일 de-correlated 진입증거 headline ∈ [0,~2.45] (진단/귀속 carry).

    side: "long"/"short"(zstr 측 선택). 미present 신호는 honest-cap(제외, 재정규화). 빈 신호 → 0.0.
    include_conviction: profile-unverified 엔진은 False(generic conviction 제외, D-4b).
    """
    sigs = _collect_favorability_signals(ctx, conviction, side, include_conviction=include_conviction)
    if not sigs:
        return 0.0
    score_abs = statistics.fmean(sigs)                 # |Score| ∈[0,1] (직교 family mean)
    n = len(sigs)
    br = br_eff_from_groups(n, n)                       # 직교 family → √BR_eff 보상(상관 할인)
    return round(score_abs * math.sqrt(max(0.0, br)), 4)


_TILT_MAX_PTS = 5.0    # 절대 점수 delta 상한. 등급경계 최소간격(A+80/A70=10, grade_min≤75) > 5 → 등급 1칸 max 보장.
_BR_FULL = br_eff_from_groups(5, 5)   # 만(full) breadth √BR 정규화 기준(신호 5 = sq/conv/zstr/of/scn)


def apply_evidence_tilt(raw_score, ctx: Mapping[str, Any], conviction: float, side: str,
                        *, include_conviction: bool = True):
    """raw analysis_score [0,100] 에 C-slice A' 품질을 가산해 진입 결정값(A')을 산출 (A→A' 교체).

    delta = MAX_PTS · centered · shrink, centered = 2·mean_fav − 1 ∈[−1,1](중립 0 → 점수 불변=byte-identical).
    강한 증거 → +(점수↑, fire 촉진) / 약한 증거 → −(점수↓, block). **breadth-shrink**: shrink=√(BR_eff(n)/BR_full)
    → 신호 적으면 권위 축소(sparse-evidence 일괄강등 방지, Codex S1). 빈 신호/비유한 raw → raw 불변(fail-soft).

    수치 prior(0-A, 데이터 재보정은 제일 마지막): **절대 ±5점**(곱셈 아님) = 등급경계 최소간격보다 작아 등급
    다단 점프 차단(Codex S1: 곱셈 ±15% 는 80→68=A+→C 가능). breadth-가중 = 증거 두께만큼만 권위(Grinold-Kahn
    alpha-combination, 상관 중복은 bounded tilt). 좌표/born_pct 무관(점수만). 방향=setup 불변(품질 가감, veto 아님).
    """
    if not isinstance(raw_score, (int, float)) or not math.isfinite(float(raw_score)):
        return raw_score
    r = float(raw_score)
    sigs = _collect_favorability_signals(ctx, conviction, side, include_conviction=include_conviction)
    if not sigs:
        return int(round(r))
    mean_fav = statistics.fmean(sigs)                  # ∈[0,1], 중립 0.5
    centered = 2.0 * mean_fav - 1.0                    # ∈[−1,1], 0=중립
    n = len(sigs)
    shrink = math.sqrt(max(0.0, br_eff_from_groups(n, n)) / _BR_FULL) if _BR_FULL > 0 else 0.0
    shrink = min(1.0, shrink)                          # 신호 적을수록 →0(권위 축소)
    delta = _TILT_MAX_PTS * centered * shrink          # ∈[−5,+5]·shrink (등급 1칸 max)
    return int(max(0, min(100, round(r + delta))))


__all__ = ["compute_entry_evidence", "apply_evidence_tilt"]
