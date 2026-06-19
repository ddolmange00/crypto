"""engine/observe/analysis/tradeability.py — Market Tradeability 통합 상태 (#2, 2026-06-14).

TARGET_ARCHITECTURE §1 상단 HARD 레이어 "지금 거래할 시장인가?"의 **통합 read-model**.

대표님 설계(2026-06-14): Tradeability 는 새 엔진이 아니라 **이미 흩어진 상위 차단기를 하나의 상태값으로
모으는 작업**이다. 현재 코드에 이미 존재:
  - daily_bias_report.verdict == STAND_DOWN     (일일 바이어스 관망)
  - session_risk_schedule.entry_permission       (ALLOWED/CAUTIOUS/BLOCKED)
  - event_hierarchy.event_severity >= 85         (FOMC 등 tier1 이벤트)
  - vol_state (panic/elevated/vol_of_vol_high)   (변동성 레짐)
  - kill_switch.should_block_entry()             (디스크 킬)
이들이 *제각각* 진입을 막는다(confluence/executor/scan early-return). 본 모듈은 이를 **단일
TradeabilityState(verdict + score + reasons)**로 집계해 가시화한다(대시보드 "Tradeability 82 NORMAL").

⚠️ **v1 = observe(read-model). 행동 무변경.** 실제 차단은 여전히 기존 게이트(scan STAND_DOWN/BLOCKED
early-return·confluence stand_down·kill_switch)가 수행한다. 본 모듈은 *집계만* 한다(아무것도 막지 않음).
enforce(Tradeability 가 단일 canonical 상단 게이트가 되어 흩어진 차단을 *대체*)는 별도 작업 — 그땐 score
caps 가 아니라 verdict 가 게이트하고 codex_required(gate_policy) 검수.

⚠️ 임계 정직(0-A): verdict 는 *기존 SSOT 범주*(session permission·bias verdict·event_severity 85=
event_hierarchy.STAND_DOWN_SEVERITY)에서만 유도 — 새 magic number 없음. vol 은 보조 caution(단독 STAND_DOWN
아님). score(0-100)는 *표시용 rollup*(verdict-capped liquidity_score)이지 캘리브레이션된 edge 지표 아님.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import List, Optional, Tuple

from engine.observe.analysis.event_hierarchy import STAND_DOWN_SEVERITY  # SSOT 85 (직관 아님)

NORMAL = "NORMAL"
CAUTIOUS = "CAUTIOUS"
STAND_DOWN = "STAND_DOWN"


@dataclass(frozen=True)
class TradeabilityState:
    """시장 거래적합성 통합 상태(observe). verdict 가 의미, score 는 표시 rollup."""

    verdict: str                  # NORMAL | CAUTIOUS | STAND_DOWN
    score: int                    # 0-100 (verdict-capped liquidity rollup, 표시용)
    reasons: Tuple[str, ...]      # 발화한 standdown/caution 사유

    def to_dict(self) -> dict:
        return asdict(self)


def compute_tradeability(
    *,
    bias_verdict: Optional[str] = None,        # DailyBiasReport.verdict
    session_permission: Optional[str] = None,  # SessionContext.entry_permission
    liquidity_score: Optional[int] = None,     # SessionContext.liquidity_score (0-100)
    vol_state: Optional[str] = None,           # VolState.state (calm/normal/elevated/panic/unknown)
    vol_of_vol_high: bool = False,             # VolState.vol_of_vol_high
    event_severity: int = 0,                   # 활성 이벤트 최대 severity
    kill_block: bool = False,                  # kill_switch.should_block_entry()
) -> TradeabilityState:
    """흩어진 상위 차단 신호 → 단일 TradeabilityState. 순수(부수효과 0)·fail-soft(None 허용).

    precedence: STAND_DOWN(거래금지) > CAUTIOUS(주의) > NORMAL. STAND_DOWN 범주는 SSOT(직관 아님):
      - bias verdict == STAND_DOWN
      - session permission == BLOCKED
      - event_severity >= STAND_DOWN_SEVERITY(85)
      - kill_switch block
    CAUTIOUS(보조): session CAUTIOUS · vol panic/elevated · vol_of_vol_high · 활성 이벤트(0<sev<85).
    """
    bv = str(bias_verdict or "").upper()
    sp = str(session_permission or "").upper()
    vs = str(vol_state or "").lower()
    sev = int(event_severity or 0)

    standdown: List[str] = []
    if bv == STAND_DOWN:
        standdown.append("bias_stand_down")
    if sp == "BLOCKED":
        standdown.append("session_blocked")
    if sev >= STAND_DOWN_SEVERITY:
        standdown.append(f"event_severity>={STAND_DOWN_SEVERITY}")
    if kill_block:
        standdown.append("kill_switch")

    caution: List[str] = []
    if sp == "CAUTIOUS":
        caution.append("session_cautious")
    if vs in ("panic", "elevated"):
        caution.append(f"vol_{vs}")
    if vol_of_vol_high:
        caution.append("vol_of_vol_high")
    if 0 < sev < STAND_DOWN_SEVERITY:
        caution.append("event_active")

    base = int(liquidity_score) if liquidity_score is not None else 50
    base = max(0, min(100, base))

    if standdown:
        return TradeabilityState(STAND_DOWN, min(base, 20), tuple(standdown + caution))
    if caution:
        return TradeabilityState(CAUTIOUS, min(base, 60), tuple(caution))
    return TradeabilityState(NORMAL, base, ())


__all__ = ["TradeabilityState", "compute_tradeability", "NORMAL", "CAUTIOUS", "STAND_DOWN"]
