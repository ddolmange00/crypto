"""IMP-030 — signal_cooldown 단위테스트."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.risk import signal_cooldown as sc


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    sc.reset()
    yield
    sc.reset()


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_SIGNAL_COOLDOWN_ENABLED", raising=False)
    sc.record_entry("BTC", "long", "Trend")
    assert sc.is_blocked("BTC", "long", "Trend") is False


def test_cooldown_blocks_within_window(monkeypatch):
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_MIN", "15")
    now = datetime(2026, 5, 24, 12, 0, tzinfo=timezone.utc)
    sc.record_entry("BTC", "long", "Trend", ts=now)
    # 10분 경과 — 차단
    assert sc.is_blocked("BTC", "long", "Trend", now=now + timedelta(minutes=10))
    # 20분 경과 — 통과
    assert sc.is_blocked("BTC", "long", "Trend", now=now + timedelta(minutes=20)) is False


def test_cooldown_different_engine_independent(monkeypatch):
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_MIN", "15")
    now = datetime(2026, 5, 24, 12, 0, tzinfo=timezone.utc)
    sc.record_entry("BTC", "long", "Trend", ts=now)
    # 다른 engine → 독립
    assert sc.is_blocked("BTC", "long", "Scalp3m", now=now + timedelta(minutes=5)) is False


def test_cooldown_different_side_independent(monkeypatch):
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_MIN", "15")
    now = datetime(2026, 5, 24, 12, 0, tzinfo=timezone.utc)
    sc.record_entry("BTC", "long", "Trend", ts=now)
    # 같은 engine 다른 side → 독립
    assert sc.is_blocked("BTC", "short", "Trend", now=now + timedelta(minutes=5)) is False


def test_zero_minutes_means_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SIGNAL_COOLDOWN_MIN", "0")
    now = datetime(2026, 5, 24, 12, 0, tzinfo=timezone.utc)
    sc.record_entry("BTC", "long", "Trend", ts=now)
    assert sc.is_blocked("BTC", "long", "Trend", now=now) is False
