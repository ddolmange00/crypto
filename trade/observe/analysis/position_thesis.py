"""engine/observe/analysis/position_thesis.py — Position Thesis(Layer B) 무효화 감지 (#3a, 2026-06-14).

TARGET_ARCHITECTURE §1 Layer A/B 분리 + 원칙 3(Thesis-Exit):
  - Layer A = Entry Thesis ("왜 들어갔나", 진입 시 소비) — ThesisBuilder.
  - Layer B = **Position Thesis** ("왜 들고 있나") — 본 모듈. Thesis-Exit 가 감시하는 건 B.

대표님 설계(2026-06-14): 보유 청산은 *가격*이 아니라 **논리(구조) 무효화** 기준. 단 **함정**(과거
TIME_STOP 조기컷 [[feedback_early_exit_opportunity_cost]]): 잘못 만들면 Thesis-Exit 가 아니라 Noise-Exit.
→ **구조 무효화만 사유.** ✅허용: 4H MSS flip(구조전환)·major S/R lost·liquidity thesis broken·macro
regime change. ❌금지: RSI·MACD·5m 풀백·거래량 감소(=noise, 청산 사유 아님).

⚠️ **v1(본 모듈) = 순수 감지 primitive (4H MSS flip against side).** 아직 어떤 청산도 하지 않음 —
position_monitor 가 mss_by_symbol 사이드카로 이를 *observe*(would_thesis_exit 기록)하는 배선은 #3b,
실제 청산 enforce 는 cohort(would-exit 가 실제로 +였나, 조기컷 아닌가) 검증 후 #3c(codex_required).
fresh-recompute 철학(D3 와 동일): 진입 시 stale 저장 안 하고 *현재 구조*를 매 검사 재산출.
regime/macro change(진입 baseline 대비)는 진입맥락 저장 필요 → #3b 에서 보강.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional, Tuple


@dataclass(frozen=True)
class PositionThesisState:
    """보유 논리 상태(observe). invalidated=구조 무효화(=청산 후보)."""

    invalidated: bool
    reasons: Tuple[str, ...]
    mss_4h: Optional[str]          # bullish_flip / bearish_flip / None (감사·재구성용)

    def to_dict(self) -> dict:
        return asdict(self)


def invalidated_by_mss(side: str, mss_4h: Optional[str]) -> Tuple[bool, Tuple[str, ...]]:
    """순수 side×MSS 무효화 판정(SSOT) — long=bearish_flip·short=bullish_flip 에서 invalidated.

    position_monitor(스냅샷 없이 mss_4h 사이드카만 받음)와 check_position_thesis 가 공유하는 핵심 로직.
    구조 무효화만(noise 금지). None/우호적 flip/미상 → (False, ())(보수, 조기컷 방지).
    """
    s = str(side or "").lower()
    if s == "long" and mss_4h == "bearish_flip":
        return True, ("4h_mss_bearish_flip",)     # 상승구조 깨짐 = 롱 보유논리 무효
    if s == "short" and mss_4h == "bullish_flip":
        return True, ("4h_mss_bullish_flip",)       # 하락구조 깨짐 = 숏 보유논리 무효
    return False, ()


def invalidated_by_scenario(
    side: str,
    scenario_type: str,
    mark: Optional[float],
    structural_invalidation: Optional[float],
    mss_4h: Optional[str],
    closed_close: Optional[float] = None,
    require_closed_close: bool = False,
) -> Tuple[bool, Tuple[str, ...]]:
    """시나리오 구조 기반 보유논리 무효화 판정(observe SSOT, ⑤-S1 — Position.scenario_type 첫 소비자).

    invalidated_by_mss(구조 전환)에 **scenario_type별 구조 boundary 이탈**을 더하고, 어느 시나리오의
    무효화인지 라벨링한다(cohort 귀속). 구조 무효화만(noise 금지) — 두 사유:
      (a) 4H MSS 가 포지션 반대로 flip(구조 전환) = invalidated_by_mss SSOT 재사용.
      (b) 가격이 구조 무효화선(structural_invalidation = ZoneScenario.structural_sl, 진입 시 carry) 너머 =
          setup별 구조 boundary 이탈. **P1: reason 을 archetype별로 세분**(retest_failed/reclaim_failed/band 상실 —
          cohort 귀속). **P2: 침범 판정을 종가(closed_close=15m 마감봉) 우선·mark 폴백** — wick 만 inv 를 순간
          침범하고 마감 시 회복한 경우는 발화 안 함(intrabar wick 과발화 제거 = would_thesis_exit observe 정밀화,
          ⑤-S4 enforce 선결). closed_close=None 이면 기존 mark(intrabar) 폴백 = S1/P1 거동 byte-identical(하위호환).
    scenario_type 빈값이면 라벨만 생략(legacy MR 포지션도 MSS·구조 무효화는 그대로 관측). 무효화 사유가
    하나도 없으면 (False, ())(보수, 조기컷 방지) — 빈 scenario_type 자체가 무효화를 끄지는 않는다.
    """
    s = str(side or "").lower()
    reasons: list = []
    inval_mss, mss_reasons = invalidated_by_mss(s, mss_4h)
    if inval_mss:
        reasons.extend(mss_reasons)
    # P2 (2026-06-21): structural_boundary 침범 판정 — 종가(closed_close=15m 마감봉) 우선, 미가용(None) 시
    # mark(intrabar) 폴백. 종가확인 = wick-only 침범(마감 시 회복) 발화 제거 → would_thesis_exit observe 정밀화.
    # ⑤-S4 enforce(Codex S1, 2026-06-23): require_closed_close=True 면 mark 폴백 금지 — 종가 미가용 tick 의
    # wick 기준 *실청산*(조기컷) 방지. 폴백 차단 시 breach 판정 skip(MSS flip 무효화는 가격 독립이라 계속 작동).
    _px = closed_close if closed_close is not None else (None if require_closed_close else mark)
    if _px is not None and structural_invalidation is not None:
        try:
            p = float(_px)
            inv = float(structural_invalidation)
            if inv > 0.0 and ((s == "long" and p < inv) or (s == "short" and p > inv)):
                # P1: archetype별 무효화 reason 세분 — predicate(침범 조건)는 동일, journal reason 만 archetype
                # 귀속(cohort: 어느 archetype·어느 사유가 outcome 변별). breakout/breakdown=retest 실패,
                # sweep=reclaim 실패, MR/빈값=band 상실.
                _st = str(scenario_type or "").strip()
                if "breakout_retest" in _st or "support_breakdown" in _st:
                    reasons.append("retest_failed")
                elif "sweep_reclaim" in _st:
                    reasons.append("reclaim_failed")
                else:
                    reasons.append("support_lost" if s == "long" else "resistance_lost")
        except (TypeError, ValueError):
            pass
    if not reasons:
        return False, ()
    st = str(scenario_type or "").strip()
    if st:
        reasons.append(f"scenario:{st}")
    return True, tuple(reasons)


# 가격이 구조 boundary 를 실제로 침범한 사유(closed_close 이탈) — 이 사유가 있으면 defer 금지(가격이 이미 구조 너머).
_STRUCT_BREACH_REASONS = ("retest_failed", "reclaim_failed", "support_lost", "resistance_lost")
# 4H MSS flip(가격독립) 사유 — invalidated_by_mss 가 내는 정확한 라벨(SSOT). exact-set 매칭(substring 아님)으로
# scenario:{st} 라벨 등에 "mss"/"flip" 이 섞여도 오탐 없게(2-lens S3 latent-coupling 봉합, 2026-07-14).
_MSS_FLIP_REASONS = ("4h_mss_bearish_flip", "4h_mss_bullish_flip")


def is_mss_only_invalidation(reasons: Tuple[str, ...]) -> bool:
    """thesis 무효화 사유가 **4H MSS flip(가격독립)만**이고 구조 boundary 실침범(retest_failed 등)이
    아니면 True (§8 결정5 conviction-defer 후보). MSS flip = 4H 저빈도 whipsaw-prone → 15m conviction 강하면
    defer 대상. 구조 boundary 실침범 = 가격이 이미 구조 너머 = defer 금지(S5 SL 이 곧 hit). 순수·부작용 0.

    ⚠️ 무효화 자체가 아니라 **defer 자격 분류**다 — reasons 가 비어있으면(무효화 아님) False.
    ⚠️ **exact-set 매칭**(substring 아님, 2-lens S3): mss/breach 사유는 정확한 라벨 집합으로만 판정 →
       ``scenario:{type}`` 라벨(고정 vocab)에 우연히 "mss"/"flip" 이 섞여도 오탐 없음.
    """
    if not reasons:
        return False
    struct_breach = any(r in _STRUCT_BREACH_REASONS for r in reasons)
    mss_flip = any(r in _MSS_FLIP_REASONS for r in reasons)
    return mss_flip and not struct_breach


def mss_4h_from_snapshot(snapshot: Any) -> Optional[str]:
    """snapshot.candles_4h → 4H MSS flip 방향(bot monitor 사이드카용). 순수·fail-soft(실패 None)."""
    try:
        from trade.observe.analysis.trend_reversal import detect_structure_shift
        return detect_structure_shift(getattr(snapshot, "candles_4h", None))
    except Exception:  # noqa: BLE001 — 산출 실패 None(무효화 아님)
        return None


def check_position_thesis(side: str, snapshot: Any) -> PositionThesisState:
    """보유 포지션의 Layer B(구조) 무효화 여부 — 4H MSS 가 포지션 *반대*로 flip 했나. 순수·fail-soft.

    side: "long" | "short". snapshot: MarketSnapshot(candles_4h 필요). invalidated_by_mss(SSOT) 위임.
    """
    mss_4h = mss_4h_from_snapshot(snapshot)
    invalidated, reasons = invalidated_by_mss(side, mss_4h)
    return PositionThesisState(invalidated=invalidated, reasons=reasons, mss_4h=mss_4h)


__all__ = [
    "PositionThesisState", "check_position_thesis", "invalidated_by_mss",
    "invalidated_by_scenario", "mss_4h_from_snapshot", "is_mss_only_invalidation",
]
