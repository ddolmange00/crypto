"""engine/execute/execution/pre_tp_trail_defer.py — pre-TP 이익트레일 'trend-alive 보류' 게이트(live).

데이터 근거(session_20260608_2230, 210 closes + 209 post-exit drift):
- Day15m swing `TRAILING_SL_HIT` 18건 중 **14건이 TP1 전 청산** = `pre_tp_profit_trail` 트레일에서 발생.
- 그 swing 트레일 청산: MFE **1.40%** → 실현 +0.33%(약 **1.07%p 반납**), 청산 후 +0.89%(120m) 추세 지속.
- = 추세 살아있는데 minor 풀백이 ATR×3 트레일 SL 을 쳐서 **러너를 조기 절단**(winner 컷).

해법(adaptive_time_stop RUNNER 로직 이식): 트레일 tighten 직전, 추세가 살아있으면 그 tighten 을
'보류'해 러너에 room 을 준다. adaptive_time_stop 이 TIME_STOP 에 적용한 것과 **동일 원리**(trend_aligned
AND favorable_r≥proof AND peak 대비 giveback 작음 = RUNNER)를 trailing-SL 에 적용. 추세가 죽으면
(giveback 큼 = EXHAUSTION) 보류 안 함 = 트레일이 정상적으로 이익 잠금.

R9(2026-06-23, 대표님 도리): observe 중간상태 제거 — on/off live 고정(default ON).
  - on(기본): trend-alive(RUNNER) 면 호출자가 트레일 tighten skip(러너 room).
  - off(env CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED=0): 판정 자체 안 함(기존 트레일 정상=rollback).
⚠️ 안전: defer 는 *보호 tighten 을 이번 cycle 생략*할 뿐 SL 을 손실측으로 옮기지 않는다(no-retreat 무관 —
SL 후퇴 아님, 전진 보류). 추세죽음(giveback>cap=EXHAUSTION)엔 보류 안 함=트레일 정상 이익잠금.
임계(proof 0.5/giveback 0.5)=adaptive_time_stop(이미 live)과 동일 = 일관 0-A.
⚠️ pre_tp_giveback(R9-7 live)와 계층 관계: giveback 0.3~0.5R 구간은 본 게이트가 ATR-트레일 skip(러너
room)하되 giveback 이 profit floor 를 lock — 상호배타 아닌 의도된 이중보호(둘 다 no-retreat SL↑, Codex S1).

순수 함수 — 부작용 0. 호출자(position_monitor)가 trend_aligned/favorable_r/max_favorable_r 주입.
⚠️ codex_required(청산/SL 경로) — /codex-safety + /codex-quant 검수. 실거래 무관(SL 타이밍 정책).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Optional


def is_enabled() -> bool:
    """on/off (default ON=live defer). R9(2026-06-23, 대표님 도리): mode(observe/enforce) 제거 —
    검증설계 live 고정. on=trend-alive 면 트레일 tighten skip(러너 room). off(env
    CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED=0)=판정 안 함(기존 트레일 정상=rollback)."""
    raw = os.getenv("CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _proof_r() -> float:
    # RUNNER 입증 최소 favorable_r. adaptive_time_stop CRYPTO_ATS_PROOF_R 와 동일 기본(0.5) — 정의 일관.
    return _env_float("CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R", 0.5)


def _giveback_cap() -> float:
    # peak 대비 되돌림 허용. 초과 = 추세죽음(EXHAUSTION) → 보류 안 함(트레일이 이익 잠금). ats 와 동일 기본.
    return _env_float("CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R", 0.5)


@dataclass(frozen=True)
class TrailDeferDecision:
    would_defer: bool            # trend-alive → 트레일 tighten 보류 권고
    trend_alive: bool            # RUNNER 판정(추세 살아있음)
    giveback_r: Optional[float]  # peak−fav (관측). None = peak 미상
    favorable_r: Optional[float]
    reason: str


def evaluate_trail_defer(
    *,
    trend_aligned: Optional[bool],
    favorable_r: Optional[float],
    max_favorable_r: Optional[float],
) -> TrailDeferDecision:
    """추세 살아있으면(RUNNER) 트레일 tighten 보류 권고. adaptive_time_stop RUNNER 판정 이식.

    would_defer = trend_aligned AND favorable_r≥proof AND (peak−fav)≤giveback_cap.
    - trend_aligned None/False → 보류 안 함(추세 미정렬/미상 = 보수적으로 트레일 정상).
    - favorable_r<proof → 미입증(아직 충분한 이익 아님) → 트레일 정상.
    - max_favorable_r None(재시작/legacy 첫 tick) → giveback 과소평가 위험 → 보류 보류(보수, ats S2 동일).
    - giveback>cap → 추세 죽음(EXHAUSTION) → 보류 안 함(트레일이 이익 잠금 = 옳음).
    """
    proof = _proof_r()
    gcap = _giveback_cap()
    if trend_aligned is not True:
        return TrailDeferDecision(False, False, None, favorable_r, "trend_not_aligned")
    # Codex S1: NaN/inf 차단 — non-finite 가 `nan<proof`(False)·`nan>cap`(False) 통과로 would_defer=True
    # 오판(stale mark/R 산출 오류가 가짜 RUNNER 로 누설). 비유한 → 보수적 보류 안 함.
    if favorable_r is None or not math.isfinite(favorable_r):
        return TrailDeferDecision(False, False, None, favorable_r, "fav_non_finite")
    if favorable_r < proof:
        return TrailDeferDecision(False, False, None, favorable_r, f"not_proven:fav<{proof}")
    if max_favorable_r is None or not math.isfinite(max_favorable_r):
        return TrailDeferDecision(False, False, None, favorable_r, "unknown_peak")
    giveback = max(0.0, float(max_favorable_r) - float(favorable_r))
    if giveback > gcap:
        return TrailDeferDecision(False, False, giveback, favorable_r,
                                  f"exhaustion:giveback={giveback:.2f}>{gcap}")
    return TrailDeferDecision(True, True, giveback, favorable_r, "trend_alive_defer")


__all__ = ["is_enabled", "TrailDeferDecision", "evaluate_trail_defer"]
