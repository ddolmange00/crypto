"""AB-0027 / IMP-377 D8 (slice 1) — regime-dependent 리스크 한도(concurrent/single_symbol) 테스트.

검증: tighten-only 불변식(루즈닝 4중게이트·ceiling=static), master off=byte-identical, observe→static,
enforce OFF 타이트닝, ON/NEUTRAL/unknown→identity, 비활성(static≤0) no-op(활성화 금지), floor(lockout 방지).
"""
from __future__ import annotations

import pytest

from engine.risk.risk.regime_limits import resolve_concurrent_cap, resolve_single_symbol_pct


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE",
              "CRYPTO_D8_ALLOW_LOOSEN", "CRYPTO_D8_CONCURRENT_FACTOR_OFF",
              "CRYPTO_D8_SINGLE_SYMBOL_FACTOR_OFF", "CRYPTO_D8_CONCURRENT_FLOOR",
              "CRYPTO_D8_SINGLE_SYMBOL_FLOOR_PCT"):
        monkeypatch.delenv(k, raising=False)


# ── master explicit off → byte-identical (rollback identity) ─────────
def test_master_explicit_off_static_concurrent(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "0")  # rollback 경로 보존
    assert resolve_concurrent_cap(5, "off") == 5
    assert resolve_single_symbol_pct(0.30, "off") == 0.30


# ── default(미설정) = ENABLED+ENFORCE ON → 타이트닝 (2026-07-02 도리) ─
def test_default_unset_enforces_tighten(monkeypatch):
    monkeypatch.delenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", raising=False)
    assert resolve_concurrent_cap(5, "off") == 3          # 5*0.6
    assert resolve_single_symbol_pct(0.30, "off") == pytest.approx(0.201)


# ── observe (ENFORCE 명시 OFF) → static (무변경) ─────────────────────
def test_observe_is_static(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "0")  # 명시 OFF → observe
    assert resolve_concurrent_cap(5, "off", open_count=4) == 5
    assert resolve_single_symbol_pct(0.30, "off") == 0.30


# ── enforce OFF → 타이트닝 ───────────────────────────────────────────
def test_enforce_off_tightens(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    assert resolve_concurrent_cap(5, "off") == 3          # 5*0.6
    assert resolve_single_symbol_pct(0.30, "off") == pytest.approx(0.201)  # 0.30*0.67


# ── ON/NEUTRAL/unknown → identity (절대 루즈닝 X) ────────────────────
def test_on_neutral_unknown_identity(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    for reg in ("on", "neutral", "garbage", None):
        assert resolve_concurrent_cap(5, reg) == 5
        assert resolve_single_symbol_pct(0.30, reg) == 0.30


# ── 비활성(static≤0) → no-op (활성화 금지) ───────────────────────────
def test_disabled_limit_not_activated(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    assert resolve_concurrent_cap(0, "off") == 0          # 0(무제한/비활성) → 유지
    assert resolve_single_symbol_pct(0.0, "off") == 0.0


# ── floor (lockout 방지) ─────────────────────────────────────────────
def test_concurrent_floor_never_zero(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    monkeypatch.setenv("CRYPTO_D8_CONCURRENT_FACTOR_OFF", "0.01")  # 극단 → floor 1
    assert resolve_concurrent_cap(5, "off") == 1


def test_single_symbol_floor(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    monkeypatch.setenv("CRYPTO_D8_SINGLE_SYMBOL_FACTOR_OFF", "0.01")  # 0.30*0.01=0.003 → floor 0.05
    assert resolve_single_symbol_pct(0.30, "off") == pytest.approx(0.05)


# ── 루즈닝 4중게이트 (tighten-only 핵심 안전) ────────────────────────
def test_loosen_blocked_without_allow(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    monkeypatch.setenv("CRYPTO_D8_CONCURRENT_FACTOR_OFF", "2.0")       # 루즈닝 시도
    monkeypatch.setenv("CRYPTO_D8_SINGLE_SYMBOL_FACTOR_OFF", "2.0")    # 루즈닝 시도
    monkeypatch.delenv("CRYPTO_D8_ALLOW_LOOSEN", raising=False)
    assert resolve_concurrent_cap(5, "off") == 5    # ALLOW_LOOSEN off → static(루즈닝 차단)
    assert resolve_single_symbol_pct(0.30, "off") == 0.30


def test_loosen_requires_allow_flag(monkeypatch):
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    monkeypatch.setenv("CRYPTO_D8_CONCURRENT_FACTOR_OFF", "2.0")
    monkeypatch.setenv("CRYPTO_D8_ALLOW_LOOSEN", "1")  # 4중게이트 충족
    assert resolve_concurrent_cap(5, "off") == 10   # 5*2.0 (opt-in 루즈닝)


def test_floor_cannot_exceed_static_even_with_allow_loosen(monkeypatch):
    """Codex S2: floor>static + ALLOW_LOOSEN 이어도 floor 는 static 으로 클램프(floor-기반 루즈닝 차단)."""
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    monkeypatch.setenv("CRYPTO_D8_ALLOW_LOOSEN", "1")
    monkeypatch.setenv("CRYPTO_D8_CONCURRENT_FLOOR", "10")   # static 5 초과
    assert resolve_concurrent_cap(5, "off") == 5   # floor min(10,5)=5 → static, 루즈닝 X(>5 불가)
    monkeypatch.setenv("CRYPTO_D8_SINGLE_SYMBOL_FLOOR_PCT", "0.50")  # static 0.30 초과
    # floor min(0.5,0.3)=0.3 = static → max(0.3, 0.201)=0.3 (루즈닝 X, static 초과 불가).
    assert resolve_single_symbol_pct(0.30, "off") == pytest.approx(0.30)


def test_inf_factor_blocked(monkeypatch):
    """Codex S2: inf env factor → finite 가드로 default 복귀(crash/cap무력화 차단)."""
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "1")
    monkeypatch.setenv("CRYPTO_D8_ALLOW_LOOSEN", "1")
    monkeypatch.setenv("CRYPTO_D8_CONCURRENT_FACTOR_OFF", "inf")
    assert resolve_concurrent_cap(5, "off") == 3   # inf → default 0.6 → 3 (crash 없음)


# ── observe 로깅 (would-block) ───────────────────────────────────────
def test_observe_logs_would_block(monkeypatch, caplog):
    import logging
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_D8_DYNAMIC_LIMITS_ENFORCE", "0")  # 명시 OFF → observe
    with caplog.at_level(logging.INFO):
        resolve_concurrent_cap(5, "off", open_count=4, symbol="BTCUSDT")
    assert any("d8_observe_would_tighten" in r.message for r in caplog.records)
    # open=4 >= tighter 3 → would_block=True
    assert any("would_block=True" in r.message for r in caplog.records)
