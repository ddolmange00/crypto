"""IMP-075: tier × style × regime threshold resolver."""
from __future__ import annotations

import os

import pytest

from engine.decide.signal import threshold_resolver as tr


# Every key the resolver must always return.
EXPECTED_KEYS = set(tr._BASELINE_THRESHOLDS.keys())


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    tr.clear_cache()
    monkeypatch.delenv("CRYPTO_TIER_THRESHOLDS_PATH", raising=False)
    for k in list(os.environ):
        if k.startswith("CRYPTO_TH__"):
            monkeypatch.delenv(k, raising=False)
    yield
    tr.clear_cache()


# ── normalisation ────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("btc", "btc"), ("BTC", "btc"), (" btc ", "btc"),
    ("major_alt", "major_alt"), ("small_alt", "small_alt"),
    ("bogus", "major_alt"), ("", "major_alt"), (None, "major_alt"),
])
def test_normalize_tier(raw, expected):
    assert tr.normalize_tier(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("scalp", "scalp"), ("SWING", "swing"),
    ("foo", "scalp"), ("", "scalp"),
])
def test_normalize_style(raw, expected):
    assert tr.normalize_style(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("on", "on"), ("OFF", "off"), ("Neutral", "neutral"),
    # IMP-362: empty/None → neutral(기본값), non-empty invalid → off(fail-closed)
    ("", "neutral"), (None, "neutral"),
    ("zzz", "off"), ("risk_on", "off"),
])
def test_normalize_regime(raw, expected):
    assert tr.normalize_regime(raw) == expected


# ── shape / completeness ─────────────────────────────────────────────

def test_resolve_returns_every_key():
    profile = tr.resolve("BTCUSDT", "scalp", "neutral")
    assert EXPECTED_KEYS == set(profile.keys())  # exact match — no _meta pollution
    assert "_meta" not in profile


def test_resolve_safe_for_kwargs_spread():
    """Phase-2 callers will use ``func(**resolve(...))``. Ensure no extra keys."""
    profile = tr.resolve("BTCUSDT", "scalp", "neutral")
    # Every key is a valid Python identifier (str), no None/dict values mixed in
    for k, v in profile.items():
        assert isinstance(k, str)
        assert not isinstance(v, dict)


def test_resolve_meta_returns_dimensions():
    meta = tr.resolve_meta("ETHUSDT", "swing", "off")
    assert meta == {
        "symbol": "ETHUSDT", "tier": "major_alt",
        "style": "swing", "regime": "off",
    }


def test_resolve_meta_unknown_symbol():
    meta = tr.resolve_meta("PEPEUSDT", "scalp", "neutral")
    assert meta["tier"] == "small_alt"
    assert meta["symbol"] == "PEPEUSDT"


def test_unknown_symbol_falls_to_small_alt():
    # profile content reflects small_alt thresholds (grade_min higher than BTC)
    btc = tr.resolve("BTCUSDT", "scalp", "neutral")
    pepe = tr.resolve("PEPEUSDT", "scalp", "neutral")
    assert pepe["grade_min"] > btc["grade_min"]


# ── tier-specific values (verify YAML actually flows through) ────────

def test_btc_scalp_neutral_grade_min_is_50():
    # YAML 튜닝 2026-05-24 (BTC 2y CORE 백테스트): btc.scalp.neutral grade_min 55 → 50
    profile = tr.resolve("BTCUSDT", "scalp", "neutral")
    assert profile["grade_min"] == 50


def test_small_alt_off_grade_min_strictest():
    profile = tr.resolve("DOGEUSDT", "scalp", "off")
    assert profile["grade_min"] == 75


def test_btc_more_relaxed_than_small_alt_in_same_regime():
    btc = tr.resolve("BTCUSDT", "scalp", "neutral")
    small = tr.resolve("DOGEUSDT", "scalp", "neutral")
    assert btc["grade_min"] < small["grade_min"]
    assert btc["vol_mult"] < small["vol_mult"]
    assert btc["ema_pullback_pct"] < small["ema_pullback_pct"]


def test_regime_off_stricter_than_on_within_tier():
    on_ = tr.resolve("ETHUSDT", "scalp", "on")
    off = tr.resolve("ETHUSDT", "scalp", "off")
    assert off["grade_min"] >= on_["grade_min"]
    assert off["vol_mult"] >= on_["vol_mult"]
    assert off["max_open_per_tier"] <= on_["max_open_per_tier"]


# ── type coercion ────────────────────────────────────────────────────

def test_rsi_range_is_list_of_floats():
    profile = tr.resolve("BTCUSDT")
    assert isinstance(profile["rsi_long"], list)
    assert all(isinstance(x, float) for x in profile["rsi_long"])
    assert len(profile["rsi_long"]) == 2


def test_grade_min_is_int():
    profile = tr.resolve("BTCUSDT")
    assert isinstance(profile["grade_min"], int)


def test_adx_block_is_bool():
    profile = tr.resolve("BTCUSDT")
    assert isinstance(profile["adx_block"], bool)


# ── env override per-key ─────────────────────────────────────────────

def test_env_override_grade_min(monkeypatch):
    monkeypatch.setenv("CRYPTO_TH__GRADE_MIN", "42")
    profile = tr.resolve("BTCUSDT", "scalp", "neutral")
    assert profile["grade_min"] == 42


def test_env_override_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_TH__GRADE_MIN", "not_a_number")
    profile = tr.resolve("BTCUSDT", "scalp", "neutral")
    # baseline returned by _coerce when conversion fails
    assert profile["grade_min"] == tr._BASELINE_THRESHOLDS["grade_min"]


def test_env_override_bool_truthy(monkeypatch):
    monkeypatch.setenv("CRYPTO_TH__CONFIRM_CANDLE", "true")
    profile = tr.resolve("BTCUSDT", "scalp", "on")
    assert profile["confirm_candle"] is True


# ── YAML fallback / missing path ─────────────────────────────────────

def test_missing_yaml_uses_baseline(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_TIER_THRESHOLDS_PATH", str(tmp_path / "nope.yaml"))
    tr.clear_cache()
    profile = tr.resolve("BTCUSDT", "scalp", "neutral")
    # falls back to baseline value
    assert profile["grade_min"] == tr._BASELINE_THRESHOLDS["grade_min"]


def test_empty_yaml_uses_baseline(monkeypatch, tmp_path):
    p = tmp_path / "empty.yaml"
    p.write_text("")
    monkeypatch.setenv("CRYPTO_TIER_THRESHOLDS_PATH", str(p))
    tr.clear_cache()
    profile = tr.resolve("BTCUSDT")
    assert profile["grade_min"] == tr._BASELINE_THRESHOLDS["grade_min"]


# ── list_cells ────────────────────────────────────────────────────────

def test_list_cells_enumerates_all_18():
    cells = tr.list_cells()
    assert len(cells) == 18  # 3 tiers × 2 styles × 3 regimes
    triples = set(cells)
    for tier in tr.TIERS:
        for style in tr.STYLES:
            for regime in tr.REGIMES:
                assert (tier, style, regime) in triples


# ── caching / mtime ──────────────────────────────────────────────────

def test_clear_cache_forces_reload(monkeypatch, tmp_path):
    p = tmp_path / "t.yaml"
    p.write_text("btc:\n  scalp:\n    neutral:\n      grade_min: 33\n")
    monkeypatch.setenv("CRYPTO_TIER_THRESHOLDS_PATH", str(p))
    tr.clear_cache()
    a = tr.resolve("BTCUSDT", "scalp", "neutral")
    assert a["grade_min"] == 33
    # rewrite
    p.write_text("btc:\n  scalp:\n    neutral:\n      grade_min: 77\n")
    tr.clear_cache()
    b = tr.resolve("BTCUSDT", "scalp", "neutral")
    assert b["grade_min"] == 77


def test_resolve_by_tier_works_without_symbol():
    profile = tr.resolve_by_tier("small_alt", "swing", "off")
    assert profile["grade_min"] == 75


# ── 2차 검수 후속 ────────────────────────────────────────────────────

def test_resolve_meta_handles_none_symbol():
    """H-A: symbol=None 도 안전하게 처리."""
    meta = tr.resolve_meta(None, "scalp", "neutral")
    assert meta["symbol"] == ""
    assert "tier" in meta


def test_resolve_meta_handles_non_string_symbol():
    """비문자열 symbol 도 crash 없이 빈 문자열로 안전 처리."""
    meta = tr.resolve_meta(12345, "scalp", "neutral")
    assert meta["symbol"] == "12345"


def test_resolve_meta_ignores_env_override(monkeypatch):
    """M-B: meta 는 env override 무관 — dimension label은 호출 인자만 반영."""
    monkeypatch.setenv("CRYPTO_TH__GRADE_MIN", "99")
    meta = tr.resolve_meta("BTCUSDT", "scalp", "neutral")
    # tier/style/regime 은 그대로 (env override는 thresholds만)
    assert meta == {"symbol": "BTCUSDT", "tier": "btc",
                    "style": "scalp", "regime": "neutral"}


def test_coerce_list_wrong_length_falls_back():
    """M-C: rsi_long 같은 list 키가 잘못된 길이면 baseline 반환."""
    # _coerce 에 직접 잘못된 길이 list 주입
    result = tr._coerce("rsi_long", [50])
    assert result == tr._BASELINE_THRESHOLDS["rsi_long"]
    result2 = tr._coerce("rsi_long", [40, 50, 60])
    assert result2 == tr._BASELINE_THRESHOLDS["rsi_long"]


def test_coerce_list_correct_length_passes():
    """올바른 길이 list 는 그대로 coerce."""
    result = tr._coerce("rsi_long", [42, 78])
    assert result == [42.0, 78.0]


def test_kwargs_spread_no_collision():
    """**resolve(...) 가 임의 함수 시그니처와 충돌 없이 spread."""
    profile = tr.resolve("BTCUSDT", "scalp", "neutral")

    def consumer(rsi_long, rsi_short, ema_pullback_pct, vol_mult,
                 atr_sl_mult, atr_tp1_mult, atr_tp2_mult, grade_min,
                 adx_min, adx_block, confirm_candle, max_open_per_tier,
                 correlation_block_rho, funding_extreme=None, **kwargs):
        return grade_min  # 단순 검증 (AB-0027 D2: funding_extreme + **kwargs 미래 키 대비)

    result = consumer(**profile)
    assert result == 50  # BTC scalp neutral grade_min (YAML 튜닝 2026-05-24)
