"""engine/decide/signal/pattern_reliability.py — 차트패턴 신뢰도 등급 (A/B/C-folklore, observe).

② 차트패턴/방향 A→A' 슬라이스 C-5. 설계 SSOT = SIGNAL_SCENARIO_REDESIGN.md §3.1.

## 왜 (기하≠수익 — Lo-Mamaysky-Wang 2000)
차트패턴의 *기하학적 모양*(대칭삼각·페넌트·표준플래그·wedge) 자체는 방향 예측력이 거의 없다
(Lo-Mamaysky-Wang 2000, "Foundations of Technical Analysis"). edge 는 모양이 아니라 *확인조건*
(거래량 수축→확장·S/R location·HTF 정렬)에서 나온다. 본 프로젝트의 folklore 엔진들(SymmetricalTriangle·
Bull/BearFlag·Rising/FallingWedge)은 evaluate()가 **순수 geometry**(거래량/HTF 확인조건 0, 박사 진단
2026-06-20) = Lo 2000 의 "모양만, edge 없음" 그 자체.

## 등급 (literature-based reliability)
- **A** (확인구조 + measured-move, 문헌 지지): CupAndHandle·H&S·InverseH&S·DoubleBottom·DoubleTop.
  넥라인/핸들 = 구조적 무효화선 + 비대칭 = 측정가능 edge.
- **B** (방향 bias 있으나 약함, 확인 필요): AscendingTriangle·DescendingTriangle·RangeBreakout.
  수평 S/R + 경사 = 방향성(대칭삼각보다 강) but 확인조건 의존.
- **C_folklore** (방향 edge 없음, 순수 geometry — Lo 2000): SymmetricalTriangle·BullFlag·BearFlag·
  RisingWedge·FallingWedge. 방향 trigger 부적합 → weapon-toggle OFF(C-5, trade.strategy.registry).

## 도리 정합
- **observe label**: pattern_tier = 기록만(어떤 게이트/사이징/주문도 안 읽음, byte-identical). C-7 등급이
  소비 후보(tier-C down-weight). folklore *차단*은 별도 weapon-toggle(default-OFF, 가역) — 본 모듈은 라벨.
- 순수 데이터·부작용 0. 수치 아닌 분류(문헌 prior, 0-A — forward 데이터로 등급 경계 보정 대상=C-7).
"""
from __future__ import annotations

from typing import Optional

# engine_name → 신뢰도 등급. 미등록(비-차트패턴 엔진) → None(비해당).
PATTERN_TIER: dict = {
    # ── A: 확인구조 + measured-move (문헌 지지 reliability) ──
    "CupAndHandle": "A",
    "HeadAndShoulders": "A",
    "InverseHeadAndShoulders": "A",
    "DoubleBottom": "A",
    "DoubleTop": "A",
    # ── B: 방향 bias 있으나 확인 의존 ──
    "AscendingTriangle": "B",
    "DescendingTriangle": "B",
    "RangeBreakout": "B",
    # ── C_folklore: 순수 geometry, 방향 edge 없음 (Lo 2000) — C-5 weapon-toggle OFF ──
    "SymmetricalTriangle": "C_folklore",
    "BullFlag": "C_folklore",
    "BearFlag": "C_folklore",
    "RisingWedge": "C_folklore",
    "FallingWedge": "C_folklore",
}

# folklore(방향 trigger 차단 대상) — weapon-toggle default-OFF 와 정합(trade.strategy.registry).
FOLKLORE_ENGINES = frozenset(k for k, v in PATTERN_TIER.items() if v == "C_folklore")


def pattern_tier(engine_name: Optional[str]) -> Optional[str]:
    """engine_name → 'A'/'B'/'C_folklore' 또는 None(비-차트패턴). 추측 금지(미등록=None)."""
    if not engine_name:
        return None
    return PATTERN_TIER.get(str(engine_name))


def is_folklore(engine_name: Optional[str]) -> bool:
    """folklore(C등급, 순수 geometry 방향 trigger) 엔진인가."""
    return str(engine_name or "") in FOLKLORE_ENGINES


__all__ = ["PATTERN_TIER", "FOLKLORE_ENGINES", "pattern_tier", "is_folklore"]
