"""engine/decide/signal/entry_evidence.py — 통합 진입증거 결합 (④-B, record-only).

④ 진입발주 A→A' 슬라이스 ④-B. 설계 SSOT = ENTRY_ORDER_REDESIGN.md §1-2.

## 왜 (진짜 갭)
②③에서 만든 풍부한 C-slice 품질/결합 신호(C-2 sq_score·C-3 scn_pa·C-4 of_state·③ zstr·D conviction)가
산출·journaling되나 **진입 결정에 미소비** — fire/sizing 은 legacy analysis_score→grade 로 돎(심층조사 2026-06-20).
④-B = 그 신호들을 **단일 de-correlated headline 로 결합**해 fire-time 까지 carry(record-only). 결정/사이징/
좌표/born_pct 절대 불변 = byte-identical. enforce(grade/veto/size 입력)는 봇ON cohort+AUC>0.55 후(④-D/E, 제일 마지막).

## 결합 (effective_breadth 척추 — compute_conviction 동형, 신규 수학 0)
favorability 정렬 [0,1] 신호(직교 family: 품질·conviction·zone구조·order-flow·price-action)를 group denoise →
`score_abs · √br_eff_from_groups(n,n)` ∈ [0,~2.45](conviction/sq_score 동대역). 각 신호 favorability:
- sq_score/conviction/zstr = 품질↑ → /norm clamp(높을수록 좋음).
- of_state = ABSORPTION 우호(+) / EXHAUSTION 역(−) / AMBIGUOUS 중립, confidence 가중.
- scn_pa = route_agrees(가격행동↔라우팅 일치) 우호 / 불일치 역, confidence 가중.

## 도리 정합
- **record-only**: 어떤 fire veto(is_valid)/사이징(_compute_combined_mult)/좌표/born_pct 도 안 읽음(byte-identical).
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


def compute_entry_evidence(ctx: Mapping[str, Any], conviction: float, side: str) -> float:
    """ctx C-slice 신호 + conviction → 단일 de-correlated 진입증거 headline ∈ [0,~2.45] (record-only).

    side: "long"/"short"(zstr 측 선택). 미present 신호는 honest-cap(제외, 재정규화). 빈 신호 → 0.0.
    """
    s = str(side or "").lower()
    sigs: List[float] = []
    # C-2 품질 (sq_score, [0,~2.45])
    q_sq = _norm_band(ctx.get("sq_score"))
    if q_sq is not None:
        sigs.append(q_sq)
    # D conviction ([0,~2.45], 항상 전달)
    q_conv = _norm_band(conviction)
    if q_conv is not None:
        sigs.append(q_conv)
    # ③ zone 강도 (side-correct: long=지지 zstr_sup, short=저항 zstr_res)
    q_z = _norm_band(ctx.get("zstr_sup_strength" if s == "long" else "zstr_res_strength"))
    if q_z is not None:
        sigs.append(q_z)
    # C-4 order-flow favorability
    q_of = _of_favorability(ctx.get("of_state"), ctx.get("of_state_confidence"))
    if q_of is not None:
        sigs.append(q_of)
    # C-3 price-action↔라우팅 일치 favorability
    q_scn = _scn_favorability(ctx.get("scn_pa_route_agrees"), ctx.get("scn_pa_confidence"))
    if q_scn is not None:
        sigs.append(q_scn)

    if not sigs:
        return 0.0
    score_abs = statistics.fmean(sigs)                 # |Score| ∈[0,1] (직교 family mean)
    n = len(sigs)
    br = br_eff_from_groups(n, n)                       # 직교 family → √BR_eff 보상(상관 할인)
    return round(score_abs * math.sqrt(max(0.0, br)), 4)


__all__ = ["compute_entry_evidence"]
