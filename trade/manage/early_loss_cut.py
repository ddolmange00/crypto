"""engine/manage/manage/early_loss_cut.py — 조기 손실컷(L1, 순수 predicate).

데이터 캘리브레이션(mfe_path 73포지션, reconstructor SSOT): "진입 N분(기본 10)까지
peak favorable_r < X(기본 0.1R) → 컷"이 순EV **+0.243R/트리거**(n=24: 패자 20 을
−1.05R 전 ~−0.24R 서 salvage, 오컷 승자 4 비용 상회). X≥0.2R 은 순EV 음수라 금지(0.1 기본).

BE(break-even) 상향(W3)과 대칭: W3 는 BE 를 "승자 이익잠금(0.8R)"으로 늦춰 러너킬을 막고,
이 L1 은 "일찍 안 풀리는 루저(peak<0.1R)"를 −1.05R 전 조기 salvage 하는 손실보호 프리미티브다.
진짜 무브가 아직 안 온(peak<0.1R) 채 N분 경과 + TP1 미체결 + 현재 이익 아님 → 전량청산.

adaptive_time_stop.py 패턴 미러 — 순수 함수·부작용 0. 호출자(position_monitor)가 hold_minutes/
peak_favorable_r/current favorable_r/tp1_hit 주입. 실거래 무관(청산 타이밍 정책).
default ON(섀도우 검증); =0(env CRYPTO_EARLY_LOSS_CUT_ENABLED=0) → rollback(컷 안 함).

⚠️ **peak-feed 의존성(§3-J, 2026-07-08 safety REFUTE)**: 입력 peak_favorable_r/current
favorable_r 는 position_monitor 가 `_tb.is_enabled()`(CRYPTO_TRIPLE_BARRIER_ENABLED, **기본 ON**)
블록 안에서만 계산한다. 따라서 이 프리미티브는 triple_barrier 가 켜져 있어야 실동작한다 —
TB=0 이면 peak=None 이 주입돼 항상 False(컷 안 함, 보수). 즉 CRYPTO_EARLY_LOSS_CUT_ENABLED
단독으로는 불충분(TB=1 전제). giveback/adaptive-time-stop/W2 부분익절도 동일 peak-feed 공유 —
이 커플링은 신규가 아니라 기존 구조. 기본 설정(둘 다 ON)에선 정상.
"""
from __future__ import annotations

import math
import os
from typing import Optional


def early_loss_cut_enabled() -> bool:
    """on/off (default ON=섀도우 검증). off(env CRYPTO_EARLY_LOSS_CUT_ENABLED=0)=rollback(컷 없음).
    adaptive_time_stop_enabled 와 동일 falsey 규약."""
    raw = os.getenv("CRYPTO_EARLY_LOSS_CUT_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def should_early_loss_cut(
    *,
    hold_minutes: int,
    peak_favorable_r: Optional[float],
    current_favorable_r: Optional[float],
    tp1_hit: bool,
) -> bool:
    """조기 손실컷 발동 여부(순수 predicate).

    발동 조건(전부 AND):
      1. enabled (default ON)
      2. tp1_hit == False — TP1 체결 포지션은 이미 이익 실현/BE 국면, 조기컷 대상 아님
      3. peak_favorable_r < PEAK_R (기본 0.1R) — "아직 진짜 favorable 무브가 안 옴"
      4. hold_minutes ≥ MIN_HOLD_MIN (기본 10분)
      5. current_favorable_r ≤ 0 — 현재 이익 중이면 면제(보수; peak<0.1 인데 지금 + 는 드물지만
         혹시 반등 중이면 컷하지 않음)

    peak_favorable_r 또는 current_favorable_r 가 None/비유한이면 판정불가 → False(컷 안 함, 보수).

    Args:
        hold_minutes: 현재 보유(분). position_monitor 가 adaptive_time_stop 용으로 이미 산출.
        peak_favorable_r: MFE peak R (position.max_favorable_r). None → 판정 보류(컷 안 함).
        current_favorable_r: 현재 unrealized R (compute_r_multiple). None → 판정 보류(컷 안 함).
        tp1_hit: position.tp1_hit.
    """
    if not early_loss_cut_enabled():
        return False
    if tp1_hit:
        return False
    if peak_favorable_r is None or not math.isfinite(peak_favorable_r):
        return False
    if current_favorable_r is None or not math.isfinite(current_favorable_r):
        return False
    min_hold = _env_int("CRYPTO_EARLY_LOSS_CUT_MIN_HOLD_MIN", 10)
    peak_thresh = _env_float("CRYPTO_EARLY_LOSS_CUT_PEAK_R", 0.1)
    if hold_minutes < min_hold:
        return False
    if peak_favorable_r >= peak_thresh:
        return False
    if current_favorable_r > 0:
        return False
    return True


# [삭제됨] conviction 컷(slice2b) — 2026-07-13: 배포 predicate(컷-only·current≤0·불타기 없음, 15m)로
# 재검증하니 net-negative(would-be-winner 눌림 over-cut 이 loser salvage 압도, 전 임계서). 구 "−0.20
# sweet spot" 은 confounded(불타기/트레일 포함 policy 에서 측정, quant REFUTE). 2-factor conviction 이
# "죽을 loser"와 "되살아날 winner 눌림"을 15m 서 못 가름 → 라이브 미도입(도리: 검증후켜기 게이팅 금지 →
# 삭제). 소프트prior 로 conviction 강해지면 재도입. 트레일-defer(slice2a)는 +EV 검증돼 유지.


__all__ = [
    "early_loss_cut_enabled",
    "should_early_loss_cut",
]
