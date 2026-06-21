"""engine/decide/signal/order_flow_state.py — order-flow 상태 분류 (absorption/exhaustion, observe).

② 차트패턴/방향 A→A' 슬라이스 C-4. 설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §5 + C-4 row.

## 무엇이 *진짜* additive인가 (박사 진단 2026-06-20 — 중복·반증 회피)
over_extension_gate(execute/execution)는 이미 2-factor(ext_score 기하확장 × flow_confirm −1..+1) →
action(pass/block/size_down/queue_pullback)을 *observe* 산출한다. 그 EXHAUSTION 축(extended + flow 역행
→ block)은 **이미 존재** = C-4가 재구현하면 이중구현 함정. 게다가 "exhaustion→suppress" 명제는
**데이터 반증**(project_over_extension_enforce_refuted: ext↑→net-R↑, would-block=least-bad, 진짜 손실원=
저-ext chop). → enforce 금지(observe만), 명제 과신 금지.

**유일한 비중복·비반증 축 = ABSORPTION**: 저-ext(가격 미확장) + 강한 *방향* flow(CVD 확인 + 고거래량) =
매집/흡수(anticipatory-OK). over_ext의 action 매핑은 저-ext를 전부 `pass`로 뭉개 "흡수 vs 무신호"를
구분 못 한다(over_extension_gate.py:217). 그 빠진 라벨이 본 모듈. 특히 1m momentum 경로(Scalp1m
entry=last.close, build_zone_scenario 우회 → born_pct pullback 불변 미적용)에서 차별적 가치(끝물 vs 흡수).

## 핵심 안전 설계 (lookahead·recompute·learning-loop 위험 0)
- **새 z-score/CVD/네트워크 호출 안 함** — over_ext *verdict 컴포넌트만* 소비(이미 산출·lookahead-safe·
  recorded). 새 rolling stat 도입 시 lookahead discipline + §6(Codex+Quant) 부담 → 회피. real-taker
  footprint(cvd_imbalance) 업그레이드는 enforce-grade 잔여(divergence_baseline lookahead 규율 필요).
- **재계산 0**: over_ext 의 ext_score/flow_confirm 을 *재유도 안 함*(C-2 vs conviction 동일 규율 —
  divergence 차단). over_ext _thresholds() 재사용(임계 드리프트 차단).

## 도리 정합
- ⚠️**④-D′ 이후 정정**: of_state 는 `entry_evidence` tilt 가 favorability 신호로 **읽어 analysis_score ±5점 변경 →
  fire-grade 간접 영향**(kill=`CRYPTO_ENTRY_EVIDENCE_TILT=0`). over_ext **단일 SSOT action 경로(executor)는 불변** —
  본 모듈은 *라벨* 부착이지 병렬 게이트 아님. enforce(특히 suppress)는 refuted 코호트 뒤집는 forward + Codex 후에만(§8).
  (구 "어떤 게이트/사이징도 안 읽음/byte-identical" 문구는 tilt 배선으로 stale — 2026-06-22 정정.)
- 방향=setup 불변(분류는 측정). 수치=over_ext 임계 재사용 + 설계 prior(0-A).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

# 상태 라벨.
ABSORPTION = "absorption"   # 저-ext + 강한 방향 flow + 고거래량 = 매집(anticipatory-OK)
EXHAUSTION = "exhaustion"   # extended + flow 역행 = 끝물(over_ext block 의 relabel, suppress는 데이터반증)
AMBIGUOUS = "ambiguous"     # 어느 것도 아님


def _finite(v: object, default: float = 0.0) -> float:
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


@dataclass(frozen=True)
class OrderFlowState:
    """order-flow 상태 분류(observe). over_ext verdict 재사용 relabel — 병렬 게이트 아님."""
    state: str                     # absorption/exhaustion/ambiguous
    confidence: float              # [0,1]
    extended: bool                 # over_ext extended(ext≥block or hardcap)
    flow_confirm: float            # over_ext flow_confirm(-1..+1, side-relative) — 재사용
    ext_score: float               # over_ext ext_score(0..1) — 재사용
    high_volume: bool              # rvol 컴포넌트 +1(≥2×)
    cvd_confirms: bool             # cvd 컴포넌트 +1(방향 확인)

    def as_observe_dict(self) -> dict:
        return {
            "of_state": self.state,
            "of_state_confidence": round(self.confidence, 4),
            "of_extended": self.extended,
            "of_high_volume": self.high_volume,
            "of_cvd_confirms": self.cvd_confirms,
        }


def classify_order_flow_state(verdict: Any, *,
                              thresholds: Optional[Tuple[float, float, float]] = None
                              ) -> Optional[OrderFlowState]:
    """over_ext OverExtensionVerdict → order-flow 상태(observe). verdict 컴포넌트만 소비(재계산 0).

    thresholds: (ext_block, ext_mid, flow_strong_thr). 미지정 시 over_extension_gate._thresholds() 재사용
    (임계 SSOT 단일화 — 드리프트 차단). verdict None/malformed → None.
    """
    if verdict is None:
        return None
    ext_score = _finite(getattr(verdict, "ext_score", None), default=float("nan"))
    flow_confirm = _finite(getattr(verdict, "flow_confirm", None), default=0.0)
    if not math.isfinite(ext_score):
        return None
    hardcap = bool(getattr(verdict, "hardcap", False))
    flow_strong = bool(getattr(verdict, "flow_strong", False))
    comps = getattr(verdict, "flow_components", None)
    if not isinstance(comps, dict):   # Codex S3: non-mapping(list 등) → .get crash 방지(fail-soft 계약)
        comps = {}

    if thresholds is None:
        try:
            from engine.execute.execution.over_extension_gate import _thresholds
            ext_block, ext_mid, flow_strong_thr, _sm = _thresholds()
        except Exception:  # noqa: BLE001 — fail-soft prior(over_ext 기본값과 동대역)
            ext_block, ext_mid, flow_strong_thr = 0.80, 0.55, 0.5
    else:
        ext_block, ext_mid, flow_strong_thr = thresholds

    cvd_confirms = _finite(comps.get("cvd"), 0.0) > 0.0     # CVD 방향 확인(+1)
    high_volume = _finite(comps.get("rvol"), 0.0) > 0.0     # rvol≥2 고거래량(+1)
    extended = (ext_score >= ext_block) or hardcap

    # ── 분류 (over_ext 컴포넌트만) ──
    state = AMBIGUOUS
    confidence = 0.0
    if extended and flow_confirm < 0.0:
        # 가격 확장 + flow 역행 = EXHAUSTION (over_ext block 의 relabel; suppress는 데이터반증→observe).
        state = EXHAUSTION
        confidence = min(1.0, 0.5 + 0.5 * min(1.0, abs(flow_confirm)))
    elif (not extended) and ext_score < ext_mid and flow_confirm >= flow_strong_thr and high_volume:
        # 저-ext(미확장) + 강한 방향 flow + 고거래량 = ABSORPTION(매집, anticipatory-OK). over_ext가
        # `pass`로 뭉개는 축 — 유일 비중복·비반증 라벨. flow_strong(CVD∧TFI∧RVOL)이면 확신 가산.
        state = ABSORPTION
        base = 0.5 + 0.5 * min(1.0, flow_confirm)
        confidence = min(1.0, base + (0.15 if (flow_strong and cvd_confirms) else 0.0))
    else:
        state = AMBIGUOUS
        # 약한 신호: extended나 mid-flow면 약간의 정보.
        confidence = 0.3 if (extended or ext_score >= ext_mid) else 0.2

    return OrderFlowState(
        state=state, confidence=round(max(0.0, min(1.0, confidence)), 4),
        extended=bool(extended), flow_confirm=flow_confirm, ext_score=ext_score,
        high_volume=bool(high_volume), cvd_confirms=bool(cvd_confirms),
    )


__all__ = ["OrderFlowState", "classify_order_flow_state",
           "ABSORPTION", "EXHAUSTION", "AMBIGUOUS"]
