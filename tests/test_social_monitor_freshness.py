"""social_monitor_client 신선도/시각 파싱 위생 — 미러스윕 #3(scanner) F2.

`_parse_iso` 가 항상 tz-aware 를 반환해야 한다(naive 반환 시 aware `now` 와 빼기 → TypeError → get_social_events
전체 예외). RFC2822(무offset)·ISO(무offset)·ISO(offset)·Z·쓰레기 입력 커버. 순수함수라 네트워크 불요.
"""
from __future__ import annotations

from engine.observe.scanner.social_monitor_client import _parse_iso


def test_rfc2822_without_offset_is_aware():
    d = _parse_iso("Thu, 15 May 2025 12:00:00")   # RFC2822, 무 offset → 과거 naive 반환 버그
    assert d is not None and d.tzinfo is not None


def test_rfc2822_with_offset_is_aware():
    d = _parse_iso("Thu, 15 May 2025 12:00:00 +0000")
    assert d is not None and d.tzinfo is not None


def test_iso_without_offset_is_aware():
    d = _parse_iso("2025-05-15T12:00:00")
    assert d is not None and d.tzinfo is not None


def test_iso_z_suffix_is_aware():
    d = _parse_iso("2025-05-15T12:00:00Z")
    assert d is not None and d.tzinfo is not None


def test_garbage_returns_none():
    assert _parse_iso("not-a-date") is None
    assert _parse_iso("") is None
    assert _parse_iso(None) is None


def test_aware_value_subtractable_from_aware_now():
    # 핵심 회귀: 반환값이 aware `now` 와 산술 가능(naive 면 TypeError)
    from datetime import datetime, timezone
    d = _parse_iso("Thu, 15 May 2025 12:00:00")
    _ = (datetime.now(timezone.utc) - d).total_seconds()   # 예외 없어야 함
