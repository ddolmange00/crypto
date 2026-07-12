"""pre_tp_trail_defer — adaptive_time_stop RUNNER 의미를 trailing-SL 에 이식한 보류 게이트 검증.

핵심: 추세 살아있고(trend_aligned) 충분히 이익(fav≥proof) + peak 대비 되돌림 작으면(giveback≤cap)
→ would_defer=True(러너 보호). 추세죽음/미정렬/미입증/peak미상 → would_defer=False(트레일 정상)."""
from __future__ import annotations

import importlib

import pytest

import trade.manage.pre_tp_trail_defer as g


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # M-B(2026-07-12): 임계 env 통합 — CRYPTO_MANAGE_PROOF_R/GIVEBACK_CAP(구 CRYPTO_PRE_TP_TRAIL_DEFER_*
    # + CRYPTO_ATS_* fallback). 격리 위해 통합·레거시 env 전부 클린.
    for k in ("CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED", "CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R",
              "CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R", "CRYPTO_MANAGE_PROOF_R",
              "CRYPTO_MANAGE_GIVEBACK_CAP", "CRYPTO_ATS_PROOF_R", "CRYPTO_ATS_GIVEBACK_R",
              "CRYPTO_TP_DOWN_GIVEBACK_R"):
        monkeypatch.delenv(k, raising=False)
    importlib.reload(g)
    yield


def _ev(trend, fav, peak):
    return g.evaluate_trail_defer(trend_aligned=trend, favorable_r=fav, max_favorable_r=peak)


# ── 핵심: trend-alive RUNNER 면 defer ───────────────────────────────────────
def test_trend_alive_runner_defers():
    # 추세정렬 + fav 1.4R(>0.5 proof) + giveback 0.0(peak=fav) → 보류(러너 보호)
    d = _ev(True, 1.4, 1.4)
    assert d.would_defer is True and d.trend_alive is True
    assert d.giveback_r == 0.0 and d.reason == "trend_alive_defer"


def test_small_giveback_still_defers():
    # peak 1.5, fav 1.2 → giveback 0.3 ≤ 0.5 cap → 여전히 defer
    d = _ev(True, 1.2, 1.5)
    assert d.would_defer is True
    assert abs(d.giveback_r - 0.3) < 1e-9


# ── defer 안 하는 경우들 (트레일 정상 동작) ──────────────────────────────────
def test_exhaustion_does_not_defer():
    # peak 1.5, fav 0.8 → giveback 0.7 > 0.5 cap = 추세죽음 → 보류 안 함(트레일이 이익 잠금)
    d = _ev(True, 0.8, 1.5)
    assert d.would_defer is False and d.trend_alive is False
    assert "exhaustion" in d.reason


def test_trend_not_aligned_does_not_defer():
    d = _ev(False, 1.4, 1.4)
    assert d.would_defer is False and d.reason == "trend_not_aligned"
    # None(추세 미상)도 보수적으로 보류 안 함
    assert _ev(None, 1.4, 1.4).would_defer is False


def test_not_proven_does_not_defer():
    # fav 0.3 < 0.5 proof → 아직 충분한 이익 아님 → 트레일 정상
    d = _ev(True, 0.3, 0.3)
    assert d.would_defer is False and "not_proven" in d.reason


def test_unknown_peak_conservative():
    # peak None(재시작 첫 tick) → giveback 과소평가 위험 → 보류 보류(보수, ats S2 동일)
    d = _ev(True, 1.4, None)
    assert d.would_defer is False and d.reason == "unknown_peak"


def test_none_favorable_r():
    assert _ev(True, None, 1.0).would_defer is False


def test_nan_inf_conservative():
    # Codex S1: NaN/inf 는 would_defer=True 오판 방지 — 보수적 False.
    nan = float("nan"); inf = float("inf")
    assert _ev(True, nan, nan).would_defer is False
    assert _ev(True, inf, inf).would_defer is False
    assert _ev(True, 1.4, nan).would_defer is False   # peak non-finite
    assert _ev(True, nan, 1.4).would_defer is False   # fav non-finite
    assert _ev(True, 1.4, inf).would_defer is False


# ── env 튜닝 ────────────────────────────────────────────────────────────────
def test_proof_and_giveback_env(monkeypatch):
    # M-B: 통합 env 쌍(구 CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R/GIVEBACK_R 은 deprecated) — 거동 계약 동일.
    monkeypatch.setenv("CRYPTO_MANAGE_PROOF_R", "1.0")
    monkeypatch.setenv("CRYPTO_MANAGE_GIVEBACK_CAP", "0.3")
    importlib.reload(g)
    # fav 0.8 < 1.0 proof → 미입증
    assert g.evaluate_trail_defer(trend_aligned=True, favorable_r=0.8, max_favorable_r=0.8).would_defer is False
    # fav 1.2, peak 1.6 → giveback 0.4 > 0.3 cap → exhaustion
    assert g.evaluate_trail_defer(trend_aligned=True, favorable_r=1.2, max_favorable_r=1.6).would_defer is False
    # fav 1.2, peak 1.4 → giveback 0.2 ≤ 0.3 → defer
    assert g.evaluate_trail_defer(trend_aligned=True, favorable_r=1.2, max_favorable_r=1.4).would_defer is True


# ── W3 마감: deprecated per-module env fallback 실배선(문서 계약 = 참) ──────────
def test_deprecated_env_fallback_wired(monkeypatch):
    """구 per-module env 만 설정된 환경에서 통합 SSOT(manage_proof_r/giveback_cap)가 값 반영.
    구 코드(deprecated-env-fallback-contract-false)는 이 3키를 침묵 무시(항상 0.5)했다 — 회귀 pin."""
    from trade.manage import lifecycle_state as ls
    # proof_r: 구 CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R 만 설정 → 반영(구=0.5 무시)
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_DEFER_PROOF_R", "0.8")
    assert ls.manage_proof_r() == 0.8
    # giveback_cap: 구 CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R 반영
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R", "0.2")
    assert ls.manage_giveback_cap() == 0.2
    # giveback_cap: 구 CRYPTO_TP_DOWN_GIVEBACK_R 반영(PRE_TP 미설정 시 다음 fallback)
    monkeypatch.delenv("CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R", raising=False)
    monkeypatch.setenv("CRYPTO_TP_DOWN_GIVEBACK_R", "0.15")
    assert ls.manage_giveback_cap() == 0.15
    # 우선순위: 신 키 > 구 키(통합 키 설정 시 구 키 무시)
    monkeypatch.setenv("CRYPTO_MANAGE_GIVEBACK_CAP", "0.4")
    assert ls.manage_giveback_cap() == 0.4


def test_deprecated_env_fallback_end_to_end(monkeypatch):
    """구 giveback 키가 evaluate_trail_defer 판정에 실제로 반영 — end-to-end 배선."""
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_DEFER_GIVEBACK_R", "0.3")
    importlib.reload(g)
    # fav 1.2, peak 1.6 → giveback 0.4 > 0.3 cap → exhaustion(구 코드는 0.5 cap 이라 defer)
    d = g.evaluate_trail_defer(trend_aligned=True, favorable_r=1.2, max_favorable_r=1.6)
    assert d.would_defer is False and "exhaustion" in d.reason


# ── enabled (R9: observe 제거 → on/off) ──────────────────────────────────────
def test_enabled_default_on(monkeypatch):
    monkeypatch.delenv("CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED", raising=False)
    importlib.reload(g)
    assert g.is_enabled() is True


def test_off_flag(monkeypatch):
    monkeypatch.setenv("CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED", "0")
    importlib.reload(g)
    assert g.is_enabled() is False
