"""IMP(2026-06-01) — TP/SL 트리거 기준가(lastPrice 우선 + glitch skip + sustained accept)."""
from __future__ import annotations

import pytest

from engine.execute.execution.trigger_price import resolve_trigger_price


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("CRYPTO_MONITOR_TRIGGER_USE_LAST", "1")
    monkeypatch.setenv("CRYPTO_MONITOR_TRIGGER_MAX_DEV_PCT", "5.0")
    monkeypatch.setenv("CRYPTO_MONITOR_TRIGGER_CONFIRM_TICKS", "2")
    monkeypatch.setenv("CRYPTO_MONITOR_TRIGGER_ALLOW_MARK_FALLBACK", "0")


def test_prefers_last_price():
    r = resolve_trigger_price(last_price=712.0, mark_price=716.0, last_good=711.0)
    assert r.price == pytest.approx(712.0) and r.source == "last" and not r.is_glitch


def test_use_last_off_prefers_mark(monkeypatch):
    monkeypatch.setenv("CRYPTO_MONITOR_TRIGGER_USE_LAST", "0")
    r = resolve_trigger_price(last_price=712.0, mark_price=716.0, last_good=711.0)
    assert r.price == pytest.approx(716.0) and r.source == "mark"


def test_no_last_no_mark_fallback_by_default_skips():
    # use_last ON, lastPrice 없음, mark fallback OFF(default) → skip (mark garbage 재도입 방지)
    r = resolve_trigger_price(last_price=None, mark_price=716.0, last_good=711.0)
    assert r.price is None and r.source == "none"


def test_mark_fallback_when_enabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_MONITOR_TRIGGER_ALLOW_MARK_FALLBACK", "1")
    r = resolve_trigger_price(last_price=None, mark_price=716.0, last_good=715.0)  # dev 0.14%<5%
    assert r.price == pytest.approx(716.0) and r.source == "mark"


def test_invalid_returns_none():
    assert resolve_trigger_price(last_price=0, mark_price=-1, last_good=711.0).price is None


def test_transient_glitch_skips_first_tick():
    # last 800 vs last_good 712 = +12.4% > 5% → 1틱째 = transient glitch → skip(price None)
    r = resolve_trigger_price(last_price=800.0, mark_price=805.0, last_good=712.0,
                              consecutive_glitches=0)
    assert r.price is None and r.is_glitch and r.consecutive_glitches == 1


def test_sustained_move_accepted_after_confirm():
    # 연속 2틱째(confirm_ticks=2) outlier → 실제 급변으로 accept (SL 미보호 방지)
    r = resolve_trigger_price(last_price=800.0, mark_price=805.0, last_good=712.0,
                              consecutive_glitches=1)
    assert r.price == pytest.approx(800.0) and not r.is_glitch
    assert r.source == "confirmed_move" and r.consecutive_glitches == 0


def test_normal_move_resets_counter():
    # 정상 변동(+2%) → 통과 + 카운터 리셋
    r = resolve_trigger_price(last_price=726.0, mark_price=727.0, last_good=712.0,
                              consecutive_glitches=1)
    assert r.price == pytest.approx(726.0) and r.consecutive_glitches == 0


def test_first_tick_no_last_good_uses_raw():
    r = resolve_trigger_price(last_price=712.0, mark_price=716.0, last_good=None)
    assert r.price == pytest.approx(712.0) and not r.is_glitch
