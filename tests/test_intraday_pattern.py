"""intraday_pattern.py 단위 테스트."""

from __future__ import annotations

from datetime import datetime, timezone

from engine.observe.analysis.intraday_pattern import (
    SESSION_ASIA,
    SESSION_OVERNIGHT,
    SESSION_PREMARKET,
    SESSION_US_CLOSE_WARN,
    SESSION_US_CORE,
    SESSION_US_OPEN_BURST,
    compute_intraday_score,
)


def _utc(hour: int, minute: int = 0, weekday: int = 2) -> datetime:
    """수요일 기준 UTC datetime 생성 (2026-05-13 = 수)."""
    return datetime(2026, 5, 13, hour, minute, tzinfo=timezone.utc)


def test_us_open_burst_classification():
    # UTC 14:30 = KST 23:30 (개장 직후)
    s = compute_intraday_score(_utc(14, 30))
    assert s.session == SESSION_US_OPEN_BURST
    assert s.score_long_bonus == 4
    assert s.score_short_bonus == 4


def test_us_core_high_bonus():
    """미국 정규장 코어 — 추세 추격 최적."""
    s = compute_intraday_score(_utc(17, 0))  # KST 02:00
    assert s.session == SESSION_US_CORE
    assert s.score_long_bonus == 5
    assert s.score_short_bonus == 5


def test_us_close_warn_negative_bonus():
    """미국 마감 30분 — 신규 진입 위험."""
    s = compute_intraday_score(_utc(19, 0))  # KST 04:00
    assert s.session == SESSION_US_CLOSE_WARN
    assert s.score_long_bonus == -3


def test_overnight_penalty():
    """KST 07:00 = UTC 22:00 — overnight."""
    s = compute_intraday_score(_utc(22, 0))
    assert s.session == SESSION_OVERNIGHT
    assert s.score_long_bonus == -2


def test_asia_session():
    """KST 14:00 = UTC 05:00 — 아시아 세션."""
    s = compute_intraday_score(_utc(5, 0))
    assert s.session == SESSION_ASIA
    assert s.score_long_bonus == 1


def test_premarket():
    """KST 23:00 = UTC 14:00 — 미국 프리마켓."""
    s = compute_intraday_score(_utc(14, 0))
    assert s.session == SESSION_PREMARKET
    assert s.score_long_bonus == 2


def test_weekend_additional_penalty():
    """토요일 — 모든 세션에 추가 -2."""
    saturday = datetime(2026, 5, 16, 17, 0, tzinfo=timezone.utc)  # 토 02:00 KST
    s = compute_intraday_score(saturday)
    assert s.is_weekend is True
    # US_CORE base 5 - weekend 2 = 3
    assert s.score_long_bonus == 3


def test_kst_hour_calculation():
    s = compute_intraday_score(_utc(0, 0))
    assert s.kst_hour == 9
    assert s.utc_hour == 0


def test_default_now_does_not_crash():
    """기본 인자(현재 시각) 호출도 동작."""
    s = compute_intraday_score()
    assert s.session in (
        SESSION_US_OPEN_BURST, SESSION_US_CORE, SESSION_US_CLOSE_WARN,
        SESSION_OVERNIGHT, SESSION_ASIA, SESSION_PREMARKET, "us_afternoon",
    )
