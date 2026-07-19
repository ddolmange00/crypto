"""AB-0027 / IMP-377 D4 — 동적 세션 entry_permission (regime×RVOL×events) 테스트.

검증: 롤백 정체성(flag off=static byte-identical), 이벤트 BLOCK sacred(동적 상향 불가),
상향/하향(±1 bound), observe vs enforce, degradation(None/NaN/provider 실패→중립), liq clamp,
upgrade 서브플래그, 내부 regime 조회, 이벤트 자동감지 flag.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

import trade.observe.analysis.session_risk_schedule as S

_MON = lambda h, m=0: datetime(2026, 1, 5, h, m, tzinfo=timezone.utc)   # 월요일(weekday)
_ASIA = _MON(10)        # 10:00 UTC → asia (CAUTIOUS, liq 40)
_US = _MON(16)          # 16:00 UTC → us_regular (ALLOWED, liq 90)
_FOMC = _MON(19)        # 19:00 UTC non-DST + has_fomc_today → fomc_window (BLOCKED)
_ECON = _MON(13, 30)    # 13:30 UTC non-DST + has_major_econ_release → econ_release (BLOCKED)


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ("CRYPTO_SESSION_DYNAMIC_ENABLED", "CRYPTO_SESSION_DYNAMIC_ENFORCE",
              "CRYPTO_SESSION_DYNAMIC_UPGRADE_ENABLED", "CRYPTO_SESSION_EVENT_RESOLVE_ENABLED",
              "CRYPTO_SESSION_RVOL_LOW", "CRYPTO_SESSION_RVOL_HIGH"):
        monkeypatch.delenv(k, raising=False)


def _enable(monkeypatch, enforce=False):
    # ENFORCE 는 2026-07-02 부터 default ON → 모드를 항상 명시(observe="0" rollback).
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_ENFORCE", "1" if enforce else "0")


# ── A. 롤백 정체성 (flag OFF → static byte-identical) ──────────────────
def test_rollback_identity_asia_ignores_dynamic_params(monkeypatch):
    # 극단 동적 입력이어도 flag OFF 면 정적 결과.
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "0")
    c = S.get_session_context(_ASIA, btc_rvol_ratio=5.0, regime="ON")
    assert c.session == "asia" and c.entry_permission == "CAUTIOUS" and c.liquidity_score == 40
    assert c.dynamic_applied is False and c.base_permission is None and c.btc_rvol_ratio is None


def test_rollback_identity_us_regular(monkeypatch):
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "0")
    c = S.get_session_context(_US, btc_rvol_ratio=0.1, regime="OFF")
    assert c.entry_permission == "ALLOWED" and c.liquidity_score == 90
    assert c.dynamic_applied is False


# ── B. 이벤트 창 sacred (동적 상향으로 ALLOWED 만들지 않음) ────────────
def test_fomc_size_down_not_overridden_to_allowed(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_FOMC, has_fomc_today=True, btc_rvol_ratio=5.0, regime="ON")
    assert c.session == "fomc_window"
    assert c.entry_permission == "CAUTIOUS"
    assert c.size_multiplier < 1.0
    assert c.dynamic_applied is False


def test_econ_size_down_not_overridden_to_allowed(monkeypatch):
    """CPI 창 = CAUTIOUS+size (차단 아님). 동적 레이어가 ALLOWED 로 올리지 않음(sacred)."""
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_ECON, has_major_econ_release=True, btc_rvol_ratio=5.0, regime="ON")
    assert c.session == "econ_release"
    assert c.entry_permission == "CAUTIOUS"
    assert c.size_multiplier < 1.0
    assert c.dynamic_applied is False


# ── C. 상향 (enforce) ─────────────────────────────────────────────────
def test_asia_elevated_on_upgrades_to_allowed(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_ASIA, btc_rvol_ratio=2.5, regime="ON")
    assert c.entry_permission == "ALLOWED"
    assert c.base_permission == "CAUTIOUS" and c.dynamic_applied is True


def test_elevated_rvol_regime_off_does_not_upgrade(monkeypatch):
    # 비대칭: risk-off 면 폭증이어도 상향 X (위험장에 볼륨 쫓지 않음).
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_ASIA, btc_rvol_ratio=3.0, regime="OFF")
    assert c.entry_permission == "CAUTIOUS"   # asia base, OFF+elevated=0 step


# ── D. 하향 (enforce) + ±1 bound ─────────────────────────────────────
def test_us_regular_off_downgrades(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_US, btc_rvol_ratio=1.0, regime="OFF")
    assert c.entry_permission == "CAUTIOUS" and c.base_permission == "ALLOWED"


def test_us_regular_neutral_quiet_downgrades(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_US, btc_rvol_ratio=0.3, regime="NEUTRAL")
    assert c.entry_permission == "CAUTIOUS"


def test_downgrade_never_reaches_blocked_on_rvol_alone(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_US, btc_rvol_ratio=0.2, regime="OFF")
    assert c.entry_permission == "CAUTIOUS"   # ±1: ALLOWED→CAUTIOUS, never BLOCKED


def test_cautious_session_never_blocked_by_downgrade(monkeypatch):
    """Codex S1 #1: CAUTIOUS base + 하향(-1) 은 floor=CAUTIOUS — 절대 BLOCKED 안 됨(이벤트만 BLOCK)."""
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_ASIA, btc_rvol_ratio=0.2, regime="OFF")  # quiet+OFF=-1
    assert c.entry_permission == "CAUTIOUS"   # asia(CAUTIOUS)−1 → floor CAUTIOUS, not BLOCKED


def test_weekend_off_quiet_not_blocked(monkeypatch):
    _enable(monkeypatch, enforce=True)
    weekend = datetime(2026, 1, 3, 12, tzinfo=timezone.utc)  # 토요일
    c = S.get_session_context(weekend, btc_rvol_ratio=0.2, regime="OFF")
    assert c.entry_permission == "CAUTIOUS"   # weekend(CAUTIOUS) floor, not BLOCKED


# ── E. observe vs enforce ────────────────────────────────────────────
def test_observe_returns_static_but_flags_would_change(monkeypatch):
    _enable(monkeypatch, enforce=False)   # observe (ENFORCE 명시 "0" rollback)
    c = S.get_session_context(_US, btc_rvol_ratio=1.0, regime="OFF")
    assert c.entry_permission == "ALLOWED"        # 정적 반환(무변경)
    assert c.base_permission == "ALLOWED" and c.dynamic_applied is True   # would-downgrade
    assert c.regime == "OFF"


def test_enforce_returns_dynamic(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_US, btc_rvol_ratio=1.0, regime="OFF")
    assert c.entry_permission == "CAUTIOUS"


def test_default_unset_enforce_returns_dynamic(monkeypatch):
    # 2026-07-02 도리: ENABLED·ENFORCE 미설정(default) = 동적 enforce (autouse _reset 이 delenv).
    c = S.get_session_context(_US, btc_rvol_ratio=1.0, regime="OFF")
    assert c.entry_permission == "CAUTIOUS" and c.dynamic_applied is True


# ── F. degradation (중립 폴백) ───────────────────────────────────────
def test_none_ratio_neutral_no_change(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_US, btc_rvol_ratio=None, regime="NEUTRAL")
    assert c.entry_permission == "ALLOWED" and c.liquidity_score == 90


def test_none_ratio_off_regime_still_no_change(monkeypatch):
    """Codex S1 #2: RVOL 미측정(None)=unknown → regime OFF 여도 동적 무적용(identity)."""
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_US, btc_rvol_ratio=None, regime="OFF")
    assert c.entry_permission == "ALLOWED" and c.liquidity_score == 90   # 무변경
    assert c.dynamic_applied is False


def test_nan_ratio_unknown_no_change(monkeypatch):
    _enable(monkeypatch, enforce=True)
    c = S.get_session_context(_US, btc_rvol_ratio=float("nan"), regime="OFF")
    assert c.entry_permission == "ALLOWED"        # nan → unknown → 동적 무적용
    assert c.btc_rvol_ratio is None and c.dynamic_applied is False


def test_regime_provider_failure_falls_back_neutral(monkeypatch):
    _enable(monkeypatch, enforce=True)
    def _boom():
        raise RuntimeError("provider down")
    monkeypatch.setattr("trade.observe.macro_regime_provider.get_macro_regime", _boom)
    c = S.get_session_context(_US, btc_rvol_ratio=1.0)   # regime=None → 내부 조회 → 실패 → NEUTRAL
    assert c.entry_permission == "ALLOWED" and c.regime == "NEUTRAL"


# ── G. liquidity clamp + nudge ───────────────────────────────────────
def test_liquidity_nudge_and_clamp(monkeypatch):
    _enable(monkeypatch, enforce=True)
    # us_regular base liq 90, OFF(-0.15) + quiet(-0.20) → ×0.65 → 58
    c = S.get_session_context(_US, btc_rvol_ratio=0.3, regime="OFF")
    assert c.liquidity_score == int(round(90 * 0.65))
    assert 0 <= c.liquidity_score <= 100


# ── H. upgrade 서브플래그 (downgrade-only) ───────────────────────────
def test_upgrade_disabled_blocks_upgrade(monkeypatch):
    _enable(monkeypatch, enforce=True)
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_UPGRADE_ENABLED", "0")
    c = S.get_session_context(_ASIA, btc_rvol_ratio=2.5, regime="ON")
    assert c.entry_permission == "CAUTIOUS"   # 상향 차단 → base 유지


def test_upgrade_disabled_still_allows_downgrade(monkeypatch):
    _enable(monkeypatch, enforce=True)
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_UPGRADE_ENABLED", "0")
    c = S.get_session_context(_US, btc_rvol_ratio=1.0, regime="OFF")
    assert c.entry_permission == "CAUTIOUS"   # 하향은 유지


# ── I. 내부 regime 조회 (override 없을 때) ────────────────────────────
def test_internal_regime_resolution(monkeypatch):
    _enable(monkeypatch, enforce=True)
    class _Snap:
        risk_regime = "OFF"
    monkeypatch.setattr("trade.observe.macro_regime_provider.get_macro_regime", lambda *a, **k: _Snap())
    c = S.get_session_context(_US, btc_rvol_ratio=1.0)   # regime=None → 내부 조회 = OFF
    assert c.entry_permission == "CAUTIOUS" and c.regime == "OFF"


# ── J. 이벤트 자동감지 flag (default ON — 2026-07-02, "0"=rollback) ───
def test_resolve_events_explicit_off_does_not_block(monkeypatch):
    _enable(monkeypatch, enforce=True)
    monkeypatch.setenv("CRYPTO_SESSION_EVENT_RESOLVE_ENABLED", "0")  # 명시 OFF(rollback)
    # FOMC 날짜(_ALL_FOMC) + resolve_events=True 이지만 EVENT_RESOLVE flag OFF → 차단 안 함.
    fomc_date = datetime(2026, 1, 28, 19, 0, tzinfo=timezone.utc)  # 2026-01-28 ∈ _ALL_FOMC?
    c = S.get_session_context(fomc_date, btc_rvol_ratio=1.0, regime="NEUTRAL", resolve_events=True)
    assert c.session != "fomc_window"   # 자동감지 비활성 → dead 분기 안 켜짐


def test_resolve_events_on_detects_fomc(monkeypatch):
    _enable(monkeypatch, enforce=True)
    monkeypatch.setenv("CRYPTO_SESSION_EVENT_RESOLVE_ENABLED", "1")
    # _ALL_FOMC 의 실제 날짜 사용 (2026-01-28 = FOMC).
    from trade.observe.scanner.event_calendar_client import _ALL_FOMC
    assert "2026-01-28" in _ALL_FOMC, "테스트 전제: 2026-01-28 ∈ _ALL_FOMC"
    fomc_date = datetime(2026, 1, 28, 19, 0, tzinfo=timezone.utc)
    c = S.get_session_context(fomc_date, regime="NEUTRAL", resolve_events=True)
    assert c.session == "fomc_window"
    assert c.entry_permission == "CAUTIOUS"
    assert c.size_multiplier < 1.0
