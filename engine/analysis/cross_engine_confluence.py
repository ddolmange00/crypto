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
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple

# engine_name → 직교 정보원 그룹. 미등록 엔진은 "price"(가격파생, 보수적 동일그룹).
_ENGINE_GROUP: Dict[str, str] = {
    # positioning (포지셔닝/펀딩)
    "CrowdFade": "positioning", "LongShortRatioExtreme": "positioning",
    "LongShortRatioFlatFunding": "positioning",  # Phase 4 포켓 — 원본 LSR 동일 그룹(Codex S3)
    "CrowdedSqueeze": "positioning", "FundingContrarian": "positioning",
    "Tier1FundingCliff": "positioning",
    # flow (오더플로/CVD)
    "SpotPerpCVD": "flow", "CVDDivergence": "flow", "Tier1OBIExtreme": "flow",
    "DeltaAbsorption": "flow",
    # options
    "MaxPainPin": "options",
    # basis
    "BasisExtremeFade": "basis",
    # liquidation
    "LiquidationRecover": "liquidation", "LiquidationClusterMagnet": "liquidation",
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


@dataclass(frozen=True)
class CrossEngineConfluence:
    side: str                       # 지배 방향 ("long"/"short"/"none")
    n_groups: int                   # 그 방향 직교 그룹 수(=신호 강도)
    n_engines: int                  # 그 방향 발화 엔진 수
    grade: str                      # none/single/B/A/S
    groups: Tuple[str, ...] = field(default_factory=tuple)
    engines: Tuple[str, ...] = field(default_factory=tuple)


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
    return CrossEngineConfluence(
        side=dom, n_groups=n_groups, n_engines=len(engines), grade=_grade(n_groups),
        groups=tuple(groups), engines=tuple(engines),
    )


__all__ = ["CrossEngineConfluence", "evaluate_cross_engine_confluence", "_group_of"]
