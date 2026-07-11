"""engine/decide/signal/engine_consensus.py — 다엔진 합의 결합 (IC-weight·√N_eff, observe).

② 차트패턴/방향 A→A' 슬라이스 C-1. 설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §6.
①시장분석의 effective_breadth/cross_engine 툴킷을 *엔진 합의*에 적용.

## 왜 (S1/S2 결함)
라이브 multi_tf_confluence 의 합의 boost 는 **count 기반**(1TF→+5, 2→+12, 3→+20, 4→+30,
multi_tf_confluence.py:49-61) = ①의 D1/D2 동형. 상관된 multi-TF(같은 price 구조)를 *개수*로 보상 →
4 상관 TF 를 4배(+30) 보상하나 effective breadth 는 ~1(ρ̄0.8, N_eff=N/(1+(N−1)ρ̄)). cross-소스 합의
(positioning+flow+options 직교)와 same-source 합의(TF 4개)를 구분 못 함 → selectivity 미작동(AUC 0.49).

A' = `cross_engine_confluence`(slice A, **직교 정보원 그룹 √N_eff**) 를 boost 로 매핑:
- 상관 multi-TF 4개 → 전부 'price' 1그룹 → effective_groups≈1 → boost≈0 (same-source 무보상, D2 fix).
- 직교 4그룹(positioning/flow/options/price) → effective_groups≈3.08 → strength √≈1.75 → boost≈30 (cross-소스 보상).

## 도리 정합
- **observe-only**: 라이브 analysis_score/grade/leverage(count boost)는 불변 — 신규 boost_v2 는 *기록만*
  (cohort 가 count-boost vs √N_eff-boost net-R 변별 비교, AUC>0.55 검정 전 enforce 금지, 설계 §8).
- 척추 = IR=IC·√N_eff(Grinold). IC₀ 미측정 상수(rank-invariant) → 현재 boost ∝ √N_eff(슬라이스 C-7서 측정 IC 가산).
- 방향=setup 불변(cross_engine 은 지배방향 *측정*만, veto 아님).
- 순수 함수 — 부작용 0. 수치=문헌 prior(0-A).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence, Tuple

from engine.observe.analysis.cross_engine_confluence import evaluate_cross_engine_confluence

# √N_eff → boost 스케일 (문헌 prior — 라이브 count-ladder 천장 +30 과 동대역, IC-reweightable).
# boost_v2 = round(SCALE × (strength − 1.0)), strength=√effective_groups. 1그룹(strength 1)→0(단일소스=합의無).
# 4 직교그룹(effective_groups≈3.08, strength≈1.755)→0.755×40≈30 (라이브 천장과 동대역, 단 *직교* 그룹 요구).
_NEFF_BOOST_SCALE = 40.0


@dataclass(frozen=True)
class EngineConsensus:
    """다엔진 직교그룹 합의 결합(observe). 라이브 count-boost 와 별개 진단 척도."""
    side: str                       # 지배 방향("long"/"short"/"none")
    n_engines: int                  # 그 방향 발화 엔진 수
    n_groups: int                   # 직교 정보원 그룹 수(raw count)
    effective_groups: float         # 상관 할인된 유효 독립 그룹 수(slice A n_eff_from_corr)
    strength: float                 # √effective_groups (IR=IC·√N 스케일)
    boost_v2: int                   # √N_eff-aware 합의 boost (count-ladder 의 A' 대체, observe)
    grade_v2: str                   # none/single/B/A/S (직교그룹 등급, slice A)
    groups: Tuple[str, ...] = field(default_factory=tuple)

    def as_observe_dict(self) -> dict:
        # ⚠️ 라벨 혼동 주의(latent, W2-S5): 여기 `consensus_eff_groups` 는 P2 **직교그룹 prior** 기반
        # 유효 그룹 수(rho_bar_from_groups·n_eff_from_corr, record-only 진단 척도)다. W2-S5 결합기가
        # carry 하는 `consensus_n_eff_agree`(mixing.ConsensusSizeResult) 는 **동시발화 엔진의 실측
        # side_corr** 기반 유효 breadth(load-bearing 사이즈 배수 입력)로 **다른 개념·다른 소스**다.
        # 둘은 의도적으로 병존(prior 진단 vs 실측 사이징) — 한쪽을 다른 쪽으로 대체·혼용하지 말 것.
        return {
            "consensus_side": self.side, "consensus_n_engines": self.n_engines,
            "consensus_n_groups": self.n_groups, "consensus_eff_groups": round(self.effective_groups, 4),
            "consensus_strength": round(self.strength, 4), "consensus_boost_v2": self.boost_v2,
            "consensus_grade_v2": self.grade_v2,
        }


def compute_engine_consensus(candidates: Sequence[Any]) -> EngineConsensus:
    """발화 후보(TradeSignal 들) → 직교그룹 합의 결합(observe). cross_engine_confluence 재사용.

    boost_v2 = √N_eff-aware(직교그룹만 보상, 상관 same-source 무보상) = count-ladder 의 A' 대체. observe 기록만.
    """
    cec = evaluate_cross_engine_confluence(candidates)
    strength = float(getattr(cec, "strength", 0.0) or 0.0)
    # boost_v2: 단일그룹(strength≤1)=0, 직교 다그룹일수록 √N_eff 로 상승. ≥0 클램프.
    boost_v2 = max(0, int(round(_NEFF_BOOST_SCALE * (strength - 1.0)))) if strength > 1.0 else 0
    return EngineConsensus(
        side=str(getattr(cec, "side", "none") or "none"),
        n_engines=int(getattr(cec, "n_engines", 0) or 0),
        n_groups=int(getattr(cec, "n_groups", 0) or 0),
        effective_groups=float(getattr(cec, "effective_groups", 0.0) or 0.0),
        strength=strength,
        boost_v2=boost_v2,
        grade_v2=str(getattr(cec, "grade", "none") or "none"),
        groups=tuple(getattr(cec, "groups", ()) or ()),
    )


__all__ = ["EngineConsensus", "compute_engine_consensus"]
