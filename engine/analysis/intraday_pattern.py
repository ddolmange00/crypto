"""Intraday 시간대 패턴 / 모멘텀 가산점 모듈.

PDF Microstructure 연구 + 실전 경험 기반:
- BTC 24시간 거래소이지만 미국 정규장 시간대가 유동성 최고 + 추세 강함
- 미국 개장 30분 (KST 23:30~00:00) — 변동성 폭발, 추세 진입 호기
- 미국 정규장 중반 (KST 00:00~04:00) — 추세 추격에 가장 안정적
- 미국 마감 30분 (KST 04:00~04:30) — 청산 압력, 신규 진입 자제
- 아시아 새벽 (KST 04:30~09:00) — 유동성 낮음, 노이즈

가산점 (analysis.score에 더해질 정수):
- 미국 정규장 코어 + 추세 일치: +5
- 미국 개장 직후 + 추세 일치: +3 (변동성 高)
- 아시아 새벽: -5 (유동성 부족)
- 미국 마감 30분: -3 (신규 진입 위험)
- 주말: -2 (낮은 거래량)

Refs:
- #43~51 Intraday Return Predictability / Momentum (9개)
- #58 BTC vs 미국장 시간 연동
- #59 Intraday Return Predictability under FOMC/liquidity
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional


# 세션 분류 상수
SESSION_US_OPEN_BURST = "us_open_burst"      # 23:30~00:30 KST (UTC 14:30~15:30)
SESSION_US_CORE = "us_core"                  # 00:30~04:00 KST (UTC 15:30~19:00)
SESSION_US_CLOSE_WARN = "us_close_warn"      # 04:00~04:30 KST (UTC 19:00~19:30)
SESSION_US_CLOSE_AFTERNOON = "us_afternoon"  # 04:30~06:00 KST (UTC 19:30~21:00)
SESSION_OVERNIGHT = "overnight"              # 06:00~09:00 KST (UTC 21:00~24:00)
SESSION_ASIA = "asia"                        # 09:00~22:00 KST (UTC 00:00~13:00)
SESSION_PREMARKET = "premarket"              # 22:00~23:30 KST (UTC 13:00~14:30)


@dataclass(frozen=True)
class IntradayScore:
    session: str                # SESSION_* 상수
    score_long_bonus: int       # 롱 가산점 (음수면 감점)
    score_short_bonus: int      # 숏 가산점
    is_weekend: bool
    kst_hour: int
    utc_hour: int
    reason: str                 # 설명


def _classify_session(utc_hour: int, utc_minute: int) -> str:
    """UTC 시간 → 세션 분류."""
    total_min = utc_hour * 60 + utc_minute
    # UTC 14:30~15:30 = 23:30~00:30 KST (미국 개장 폭발)
    if 14 * 60 + 30 <= total_min < 15 * 60 + 30:
        return SESSION_US_OPEN_BURST
    # UTC 15:30~19:00 = 00:30~04:00 KST (정규장 코어)
    if 15 * 60 + 30 <= total_min < 19 * 60:
        return SESSION_US_CORE
    # UTC 19:00~19:30 = 04:00~04:30 KST (마감 30분)
    if 19 * 60 <= total_min < 19 * 60 + 30:
        return SESSION_US_CLOSE_WARN
    # UTC 19:30~21:00 = 04:30~06:00 KST (정규장 종료 후)
    if 19 * 60 + 30 <= total_min < 21 * 60:
        return SESSION_US_CLOSE_AFTERNOON
    # UTC 21:00~24:00 = 06:00~09:00 KST (overnight)
    if 21 * 60 <= total_min < 24 * 60:
        return SESSION_OVERNIGHT
    # UTC 00:00~13:00 = 09:00~22:00 KST (아시아 + 유럽)
    if 0 <= total_min < 13 * 60:
        return SESSION_ASIA
    # UTC 13:00~14:30 = 22:00~23:30 KST (미국 프리마켓)
    return SESSION_PREMARKET


def compute_intraday_score(now: Optional[datetime] = None) -> IntradayScore:
    """현재 시간대 → 롱/숏 가산점.

    스마트 적용 예: 추세 일치 + US core → 롱 +5.
    confluence.score에 가산하여 등급 분류에 영향.
    """
    now = now or datetime.now(timezone.utc)
    weekday = now.weekday()
    is_weekend = weekday >= 5  # 토(5), 일(6)
    utc_h = now.hour
    utc_m = now.minute
    kst_h = (utc_h + 9) % 24

    session = _classify_session(utc_h, utc_m)

    # 세션별 기본 가산점 (long, short 동일)
    base_table: dict = {
        SESSION_US_OPEN_BURST:       (4, 4),   # 변동성 高 — 양방향 활성
        SESSION_US_CORE:             (5, 5),   # 추세 추격 최적
        SESSION_US_CLOSE_WARN:       (-3, -3), # 청산 압력
        SESSION_US_CLOSE_AFTERNOON:  (0, 0),
        SESSION_OVERNIGHT:           (-2, -2), # 유동성 낮음
        SESSION_ASIA:                (1, 1),   # 보통
        SESSION_PREMARKET:           (2, 2),   # 약한 가산
    }
    long_bonus, short_bonus = base_table.get(session, (0, 0))

    # 주말 추가 감점
    if is_weekend:
        long_bonus -= 2
        short_bonus -= 2

    reason_parts = [f"session={session}", f"KST{kst_h:02d}:{utc_m:02d}"]
    if is_weekend:
        reason_parts.append("weekend")
    reason = " ".join(reason_parts)

    return IntradayScore(
        session=session,
        score_long_bonus=long_bonus,
        score_short_bonus=short_bonus,
        is_weekend=is_weekend,
        kst_hour=kst_h,
        utc_hour=utc_h,
        reason=reason,
    )
