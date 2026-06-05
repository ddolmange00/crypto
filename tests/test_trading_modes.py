"""Trading mode preset system — env injection + override semantics."""
from __future__ import annotations

import os

import pytest

from config import trading_modes as tm


# Each mode lists every variable we want to drive; if a profile drops a
# variable in the future, this snapshot will surface the regression.
_EXPECTED_KEYS = {
    "MAX_OPEN_POSITIONS",
    "MAX_RISK_PER_TRADE_PCT",
    "MAX_LEVERAGE",
    "DEFAULT_LEVERAGE",
    "MAX_DAILY_LOSS_PCT",
    "MAX_CONSECUTIVE_LOSSES",
    "CRYPTO_MAX_PORTFOLIO_HEAT",
    "CRYPTO_DRAWDOWN_DAMPER_ENABLED",
    "CRYPTO_BREAKEVEN_R_ENABLED",
    "CRYPTO_BREAKEVEN_R_MULTIPLE",
    "CRYPTO_CONFIRMATION_CANDLE_ENABLED",
    "CRYPTO_CROSS_ENGINE_FILTER_ENABLED",
    "CRYPTO_GRADE_SIZING_ENABLED",
    "CRYPTO_GRADE_SIZE_A_PLUS",
    "CRYPTO_GRADE_SIZE_A",
    "CRYPTO_GRADE_SIZE_B",
    "CRYPTO_REVERSE_EXIT_ENABLED",
    "CRYPTO_REVERSE_EXIT_MIN_SCORE",
    "CRYPTO_POSITION_RECONCILE_ENABLED",
    "CRYPTO_ADOPTION_ENABLED",
    "CRYPTO_PERSONA_ROUTER_ENABLED",
    "CRYPTO_ADDON_ENABLED",
    "CRYPTO_VOLUME_GATE_MODE",
    "CRYPTO_VOLUME_GATE_PERCENTILE",
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Remove every key the profile touches so each test starts pristine.

    Post-cleanup is *manual* because ``apply_mode`` injects via direct
    ``os.environ[...] = ...`` assignment (not monkeypatch), so monkeypatch's
    auto-cleanup wouldn't catch those.
    """
    for k in _EXPECTED_KEYS | {"CRYPTO_TRADING_MODE"}:
        monkeypatch.delenv(k, raising=False)
    yield
    for k in _EXPECTED_KEYS | {"CRYPTO_TRADING_MODE"}:
        os.environ.pop(k, None)


# ── normalize_mode ────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("aggressive", tm.MODE_AGGRESSIVE),
    ("AGGRESSIVE", tm.MODE_AGGRESSIVE),
    (" balanced ", tm.MODE_BALANCED),
    ("최고공격", tm.MODE_ULTRA_AGGRESSIVE),
    ("공격형", tm.MODE_AGGRESSIVE),
    ("중간", tm.MODE_BALANCED),
    ("보수", tm.MODE_CONSERVATIVE),
    ("안정", tm.MODE_SAFE),
    ("safe", tm.MODE_SAFE),
    ("", None),
    (None, None),
    ("bogus", None),
])
def test_normalize_mode(raw, expected):
    assert tm.normalize_mode(raw) == expected


# ── profile contents ─────────────────────────────────────────────────

@pytest.mark.parametrize("mode", tm.ALL_MODES)
def test_every_profile_covers_expected_keys(mode):
    profile = tm.get_profile(mode)
    assert profile is not None
    missing = _EXPECTED_KEYS - profile.keys()
    assert not missing, f"{mode} missing keys: {missing}"


def test_risk_caps_decrease_monotonically():
    """ultra_aggressive ≥ aggressive ≥ balanced ≥ conservative ≥ safe"""
    ordered = [
        tm.MODE_ULTRA_AGGRESSIVE,
        tm.MODE_AGGRESSIVE,
        tm.MODE_BALANCED,
        tm.MODE_CONSERVATIVE,
        tm.MODE_SAFE,
    ]
    risk = [float(tm.get_profile(m)["MAX_RISK_PER_TRADE_PCT"]) for m in ordered]
    heat = [float(tm.get_profile(m)["CRYPTO_MAX_PORTFOLIO_HEAT"]) for m in ordered]
    assert risk == sorted(risk, reverse=True), f"risk not monotonic: {risk}"
    assert heat == sorted(heat, reverse=True), f"heat not monotonic: {heat}"


@pytest.mark.parametrize("mode", tm.ALL_MODES)
def test_profiles_keep_current_exchange_position_adoption_enabled(mode):
    profile = tm.get_profile(mode)
    assert profile is not None
    assert profile["CRYPTO_POSITION_RECONCILE_ENABLED"] == "1"
    assert profile["CRYPTO_ADOPTION_ENABLED"] == "1"


# ── apply_mode injection ─────────────────────────────────────────────

def test_apply_mode_unknown_no_op(monkeypatch):
    monkeypatch.setenv("MAX_OPEN_POSITIONS", "9")
    result = tm.apply_mode("bogus_mode_name")
    assert result is None
    assert os.environ["MAX_OPEN_POSITIONS"] == "9"  # untouched


def test_apply_mode_none_when_unset():
    # No CRYPTO_TRADING_MODE in env, no argument → returns None.
    assert tm.apply_mode() is None


def test_apply_mode_injects_all_keys():
    applied = tm.apply_mode("aggressive")
    assert applied == tm.MODE_AGGRESSIVE
    for key in _EXPECTED_KEYS:
        assert key in os.environ, f"missing injection: {key}"


def test_apply_mode_respects_explicit_override(monkeypatch):
    monkeypatch.setenv("MAX_OPEN_POSITIONS", "7")
    applied = tm.apply_mode("aggressive")
    assert applied == tm.MODE_AGGRESSIVE
    # User's explicit value preserved.
    assert os.environ["MAX_OPEN_POSITIONS"] == "7"
    # Other mode vars still injected.
    assert os.environ["CRYPTO_MAX_PORTFOLIO_HEAT"] == \
        tm.get_profile(tm.MODE_AGGRESSIVE)["CRYPTO_MAX_PORTFOLIO_HEAT"]


def test_apply_mode_empty_string_not_treated_as_override(monkeypatch):
    # Empty env var should not block injection.
    monkeypatch.setenv("CRYPTO_MAX_PORTFOLIO_HEAT", "")
    tm.apply_mode("safe")
    assert os.environ["CRYPTO_MAX_PORTFOLIO_HEAT"] == \
        tm.get_profile(tm.MODE_SAFE)["CRYPTO_MAX_PORTFOLIO_HEAT"]


def test_apply_mode_reads_env_var(monkeypatch):
    monkeypatch.setenv("CRYPTO_TRADING_MODE", "conservative")
    applied = tm.apply_mode()
    assert applied == tm.MODE_CONSERVATIVE
    assert os.environ["MAX_RISK_PER_TRADE_PCT"] == \
        tm.get_profile(tm.MODE_CONSERVATIVE)["MAX_RISK_PER_TRADE_PCT"]


def test_apply_mode_korean_alias(monkeypatch):
    monkeypatch.setenv("CRYPTO_TRADING_MODE", "최고공격형")
    applied = tm.apply_mode()
    assert applied == tm.MODE_ULTRA_AGGRESSIVE


# ── settings.load_settings integration ──────────────────────────────

def test_load_settings_picks_up_mode(monkeypatch):
    from config.settings import load_settings
    monkeypatch.setenv("CRYPTO_TRADING_MODE", "safe")
    # Ensure no explicit overrides leak from the test environment for the
    # specific keys the safe profile sets.
    for k in ("MAX_RISK_PER_TRADE_PCT", "MAX_OPEN_POSITIONS",
              "CRYPTO_MAX_PORTFOLIO_HEAT"):
        monkeypatch.delenv(k, raising=False)
    s = load_settings()
    assert s.max_risk_per_trade_pct == pytest.approx(0.005)
    assert s.max_open_positions == 1
    assert s.max_portfolio_heat_pct == pytest.approx(0.06)


def test_load_settings_explicit_override_wins(monkeypatch):
    from config.settings import load_settings
    monkeypatch.setenv("CRYPTO_TRADING_MODE", "aggressive")
    monkeypatch.setenv("MAX_OPEN_POSITIONS", "8")
    s = load_settings()
    assert s.max_open_positions == 8  # user value
    # Other vars still aggressive profile.
    assert s.max_portfolio_heat_pct == pytest.approx(0.20)
