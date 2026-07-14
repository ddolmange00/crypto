"""IMP-377 §3 — 교차엔진 confluence (독립 엣지 정렬 → 승률 메타 등급, 순수 함수).

주인님 "엣지 클수록 크게 + 저품질 남발로 100/100 깎이는 것 차단".

한 스캔에서 **여러 독립 엔진**이 같은 심볼·방향으로 동시 발화 = 직교 정보원들이 합의 = 고확신.
기존은 candidates 중 최고 score 1개만 택하고 **합의 자체(몇 개 엔진이 동의했나)를 버린다**.
본 모듈은 그 합의를 **직교 정보원 그룹 수**로 등급화한다.

핵심: 단순 엔진 수가 아니라 **직교 그룹 수**가 신호다. 가격파생 엔진 3개 동의(상관 높음)보다
positioning+flow+options 처럼 **다른 정보원** 3개 동의가 훨씬 강함(독립 증거의 곱).
  - positioning: 군중/스마트머니/펀딩 포지셔닝 (CrowdFade·LSR·CrowdedSqueeze·FundingContrarian…)
  - flow: 능동 오더플로/CVD (SpotPerpCVD·CVDDivergence·OBI·DeltaAbsorption)
  - options: 옵션 딜러 (MaxPainPin)
  - basis: perp-spot 가격괴리 (BasisExtremeFade)
  - liquidation: 청산 (LiquidationRecover·Magnet)
  - price: 가격구조/패턴/변동성/레벨 (MTF·breakout·pullback·keltner·vwap… — 상관 높음, 1그룹 취급)

등급(직교 그룹 수): 1=single, 2=B, 3=A, 4+=S. observe 측정용(차등 사이징은 후속 enforce).
순수 함수 — 부작용 0. 등급→배수는 호출부(executor)가 enforce 시 결정.

## A' 승격 (2026-06-19, MARKET_ANALYSIS_OBSERVE_REDESIGN.md §4.3)
직교 그룹 *수*(raw count)는 그룹 간 잔여 상관(ρ_cross≈0.1)을 할인하지 않는다. A' 은 effective_breadth.
n_eff_from_corr 로 **상관 할인된 유효 독립 그룹 수**(`effective_groups`)와 `IR=IC·√N` 스케일
(`strength = √effective_groups`)을 *추가* 한다(observe — 하류 sizing 배수 후보). 기존 `grade`(정수
그룹수 라벨, 해석가능)는 보존 = observe 기록 의미 안정. strength 가 enforce 시 차등사이징의 연속 입력.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple

from trade.observe.analysis.effective_breadth import n_eff_from_corr

# 그룹 간 페어 상관 prior — 직교 정보소스라 낮음(문헌/설계 prior, effective_breadth._RHO_CROSS_GROUP 동형).
# forward-IC 보정 대상(추측 아닌 연구합의값). 그룹 자체도 완전직교 아님 → N_eff 가 raw count 보다 약간 낮음.
_GROUP_CROSS_RHO = 0.1

# engine_name → 직교 정보원 그룹. 미등록 엔진은 "price"(가격파생, 보수적 동일그룹).
_ENGINE_GROUP: Dict[str, str] = {
    # positioning (포지셔닝/펀딩/센티먼트)
    "CrowdFade": "positioning", "LongShortRatioExtreme": "positioning",
    "LongShortRatioFlatFunding": "positioning",  # Phase 4 포켓 — 원본 LSR 동일 그룹(Codex S3)
    "CrowdedSqueeze": "positioning", "FundingContrarian": "positioning",
    "Tier1FundingCliff": "positioning",
    "FundingFlow": "positioning", "FearGreedExtreme": "positioning",  # C-1 보강(Codex S2): funding/OI·sentiment fade
    # flow (오더플로/CVD/오더북)
    "SpotPerpCVD": "flow", "CVDDivergence": "flow", "Tier1OBIExtreme": "flow",
    "DeltaAbsorption": "flow", "LiquidityGap": "flow",  # C-1 보강(Codex S2): orderbook gap microstructure
    # options
    "MaxPainPin": "options",
    "GEXReversal": "options",
    # basis
    "BasisExtremeFade": "basis",
    # liquidation
    "LiquidationRecover": "liquidation", "LiquidationClusterMagnet": "liquidation",
    "Tier1LiquidationReentry": "liquidation",  # C-1 보강(Codex S2): 청산 정보원
    # price/structure (상관 높음 — 한 그룹) : MTF·scalp·day·breakout·pullback·keltner·donchian·
    # vwap·naked_poc·support_dip·session_range·wyckoff·volatility_contraction 등 = 기본값 "price".
}

_GRADE_BY_GROUPS = {0: "none", 1: "single", 2: "B", 3: "A"}  # 4+ → "S"


def _group_of(engine_name: str) -> str:
    return _ENGINE_GROUP.get(str(engine_name or ""), "price")


def _grade(n_groups: int) -> str:
    if n_groups >= 4:
        return "S"
    return _GRADE_BY_GROUPS.get(max(0, n_groups), "none")


def _effective_groups(n_groups: int) -> float:
    """상관 할인된 유효 독립 그룹 수 = n_eff_from_corr(대각1, 비대각 ρ_cross) (설계 §4.3 √N_eff 의 N).

    n_groups 개 ~직교 소스의 잔여 상관(ρ_cross)을 할인. 직교(ρ=0)면 = n_groups, 상관↑면 < n_groups.
    n_groups≤1 → float(n_groups). 예: 2→1.82, 3→2.50, 4→3.08 (ρ_cross=0.1).
    """
    n = max(0, int(n_groups))
    if n <= 1:
        return float(n)
    corr = [[1.0 if i == j else _GROUP_CROSS_RHO for j in range(n)] for i in range(n)]
    return n_eff_from_corr(corr)


@dataclass(frozen=True)
class CrossEngineConfluence:
    side: str                       # 지배 방향 ("long"/"short"/"none")
    n_groups: int                   # 그 방향 직교 그룹 수(=raw count 라벨)
    n_engines: int                  # 그 방향 발화 엔진 수
    grade: str                      # none/single/B/A/S (정수 그룹수 라벨 — 해석가능, observe 안정)
    groups: Tuple[str, ...] = field(default_factory=tuple)
    engines: Tuple[str, ...] = field(default_factory=tuple)
    # A' 승격(설계 §4.3): 상관 할인된 연속 강도 — 하류 차등사이징 입력 후보(observe).
    effective_groups: float = 0.0   # n_eff_from_corr(그룹 상관행렬) — ρ_cross 할인된 유효 독립 그룹 수
    strength: float = 0.0           # √effective_groups (IR=IC·√N 스케일). enforce 시 sizing 배수 연속입력


def evaluate_cross_engine_confluence(candidates: Sequence[Any]) -> CrossEngineConfluence:
    """candidates(같은 심볼의 발화 TradeSignal 들) → 지배방향의 직교그룹 합의 등급.

    side 별로 직교그룹·엔진을 집계, **그룹 수가 최대인 방향**을 지배방향으로. 동수면 엔진 수,
    그래도 동수면 long 우선(결정적). 빈 입력/무방향 → none.
    """
    by_side_groups: Dict[str, set] = defaultdict(set)
    by_side_engines: Dict[str, list] = defaultdict(list)
    for sig in candidates or ():
        side = str(getattr(sig, "side", "") or "").lower()
        if side not in ("long", "short"):
            continue
        name = str(getattr(sig, "engine_name", "") or "")
        if not name:
            continue
        by_side_groups[side].add(_group_of(name))
        by_side_engines[side].append(name)

    if not by_side_groups:
        return CrossEngineConfluence(side="none", n_groups=0, n_engines=0, grade="none")

    # 지배방향 선정: 그룹수 → 엔진수 → long.
    def _key(side: str) -> Tuple[int, int, int]:
        return (len(by_side_groups[side]), len(by_side_engines[side]), 1 if side == "long" else 0)

    dom = max(by_side_groups.keys(), key=_key)
    groups = sorted(by_side_groups[dom])
    engines = sorted(set(by_side_engines[dom]))
    n_groups = len(groups)
    eff_groups = _effective_groups(n_groups)
    return CrossEngineConfluence(
        side=dom, n_groups=n_groups, n_engines=len(engines), grade=_grade(n_groups),
        groups=tuple(groups), engines=tuple(engines),
        effective_groups=eff_groups, strength=math.sqrt(max(0.0, eff_groups)),
    )


__all__ = ["CrossEngineConfluence", "evaluate_cross_engine_confluence", "_group_of"]
