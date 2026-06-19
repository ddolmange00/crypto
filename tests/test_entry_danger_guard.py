"""급성-위험 진입 게이트 검증 (WS 스캘프 ↔ REST 일관성).

토론 결정(2026-05-29): WS 1m 스캘프가 STAND_DOWN / session BLOCKED(FOMC/CPI) 구간에
자동 진입하던 갭을 차단. default ON, env opt-out 가능.
"""
from __future__ import annotations

from types import SimpleNamespace

from engine.risk.risk.entry_danger_guard import (
    entry_danger_block_reason,
    is_ws_scalp_event_guard_enabled,
)


def _session(permission, reason="x"):
    return lambda: SimpleNamespace(entry_permission=permission, reason=reason)


def test_enabled_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_WS_SCALP_EVENT_GUARD", raising=False)
    assert is_ws_scalp_event_guard_enabled() is True


def test_opt_out_disables(monkeypatch):
    monkeypatch.setenv("CRYPTO_WS_SCALP_EVENT_GUARD", "0")
    assert is_ws_scalp_event_guard_enabled() is False


def test_blocks_stand_down():
    reason = entry_danger_block_reason("STAND_DOWN", session_provider=_session("ALLOWED"))
    assert reason is not None
    assert "STAND_DOWN" in reason


def test_blocks_session_blocked():
    reason = entry_danger_block_reason("NEUTRAL", session_provider=_session("BLOCKED", "FOMC window"))
    assert reason is not None
    assert "BLOCKED" in reason and "FOMC" in reason


def test_allows_when_clear():
    reason = entry_danger_block_reason("LONG_FAVORED", session_provider=_session("ALLOWED"))
    assert reason is None


def test_allows_cautious_session():
    """CAUTIOUS 는 차단 아님 (BLOCKED 만 차단)."""
    reason = entry_danger_block_reason(None, session_provider=_session("CAUTIOUS"))
    assert reason is None


def test_fail_open_on_session_error():
    """세션 조회 예외 시 차단하지 않음 (REST 와 동일 fail-open)."""
    def _raises():
        raise RuntimeError("session unavailable")
    reason = entry_danger_block_reason("NEUTRAL", session_provider=_raises)
    assert reason is None


def test_stand_down_takes_precedence_over_session_error():
    def _raises():
        raise RuntimeError("boom")
    reason = entry_danger_block_reason("STAND_DOWN", session_provider=_raises)
    assert reason is not None and "STAND_DOWN" in reason
