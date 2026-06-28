"""Property-based tests for safety-critical numeric invariants (Tier-2, 2026-06-08).

CLAUDE.md §0-C lists logic errors that must never occur — e.g. `stop_loss > entry`
for a long, `tp1 < entry` for a long, `rr_ratio < 0`, and (IMP-378) a runaway
`combined_mult` where the conflicting floor lifts the product back above the
ceiling. Unit tests check a few points; these Hypothesis tests check the
*invariant across the whole input space* on the real functions.

These tests are read-only additions — they import and exercise existing engine
functions, they do not modify any engine behavior.
"""
from __future__ import annotations

import math
import os
from contextlib import contextmanager

from hypothesis import given, settings
from hypothesis import strategies as st

from engine.execute.execution.executor import _resolve_combined_mult_clamp
from engine.execute.execution.setup_quality_gate import compute_rr
from engine.risk.risk.kelly_sizing import compute_kelly_size, kelly_max_pct


# --------------------------------------------------------------------------- #
# combined_mult clamp (IMP-378) — engine/execute/execution/executor.py
# --------------------------------------------------------------------------- #
@contextmanager
def _clamp_env(cap=None, floor=None):
    keys = {"CRYPTO_COMBINED_MULT_CAP": cap, "CRYPTO_COMBINED_MULT_FLOOR": floor}
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for k, v in keys.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        yield
    finally:
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


@given(m=st.floats())  # includes NaN / +-Inf
@settings(deadline=None)
def test_clamp_default_off_is_byte_identical_noop(m):
    """No env set -> returns mult unchanged, bound=False, empty info."""
    with _clamp_env(None, None):
        out, bound, info = _resolve_combined_mult_clamp(m)
    assert bound is False
    assert info == {}
    if math.isnan(m):
        assert math.isnan(out)
    else:
        assert out == m


@given(
    m=st.floats(allow_nan=False, allow_infinity=False, max_value=0.0),
    cap=st.floats(allow_nan=False, allow_infinity=False, min_value=0.01, max_value=10.0),
    floor=st.floats(allow_nan=False, allow_infinity=False, min_value=0.0, max_value=10.0),
)
@settings(deadline=None)
def test_clamp_never_resurrects_zero_or_negative(m, cap, floor):
    """A 0 (kelly no-entry skip) or negative (bug) must pass through unchanged —
    the floor only lifts a *positive* under-floor product."""
    with _clamp_env(cap, floor):
        out, bound, _ = _resolve_combined_mult_clamp(m)
    assert out == m
    assert bound is False


@given(
    m=st.floats(allow_nan=False, allow_infinity=False, min_value=1e-6, max_value=1e6),
    cap=st.floats(allow_nan=False, allow_infinity=False, min_value=0.01, max_value=5.0),
    floor=st.floats(allow_nan=False, allow_infinity=False, min_value=0.0, max_value=10.0),
)
@settings(deadline=None)
def test_clamp_ceiling_is_inviolable(m, cap, floor):
    """For any positive product, the result never exceeds the cap — even under a
    contradictory config (floor > cap), the ceiling wins (runaway prevention)."""
    with _clamp_env(cap, floor):
        out, _, _ = _resolve_combined_mult_clamp(m)
    assert out <= cap + 1e-9


@given(
    m=st.floats(allow_nan=False, allow_infinity=False, min_value=1e-6, max_value=1e6),
    floor=st.floats(allow_nan=False, allow_infinity=False, min_value=0.0, max_value=1e6),
)
@settings(deadline=None)
def test_clamp_floor_lifts_positive_under_floor(m, floor):
    """Floor only (no cap): positive product is lifted to exactly max(m, floor)."""
    with _clamp_env(None, floor):
        out, _, _ = _resolve_combined_mult_clamp(m)
    assert math.isclose(out, max(m, floor), rel_tol=1e-9, abs_tol=1e-12)


@given(
    cap=st.floats(allow_nan=False, allow_infinity=False, min_value=0.01, max_value=5.0),
    floor=st.floats(allow_nan=False, allow_infinity=False, min_value=0.0, max_value=5.0),
)
@settings(deadline=None)
def test_clamp_nan_inf_pass_through_when_enabled(cap, floor):
    """NaN/Inf are left for the _position_size sanitizer, never clamped to cap."""
    with _clamp_env(cap, floor):
        for bad in (float("nan"), float("inf"), float("-inf")):
            out, bound, _ = _resolve_combined_mult_clamp(bad)
            assert bound is False
            if math.isnan(bad):
                assert math.isnan(out)
            else:
                assert math.isinf(out)


# --------------------------------------------------------------------------- #
# Reward/Risk — engine/execute/execution/setup_quality_gate.py
# --------------------------------------------------------------------------- #
class _Sig:
    def __init__(self, side, entry_price, stop_loss, take_profit_1):
        self.side = side
        self.entry_price = entry_price
        self.stop_loss = stop_loss
        self.take_profit_1 = take_profit_1


@given(
    entry=st.floats(min_value=1.0, max_value=1e5),
    risk=st.floats(min_value=1e-3, max_value=1e4),
    reward=st.floats(min_value=1e-3, max_value=1e4),
)
@settings(deadline=None)
def test_rr_long_well_formed_is_positive_and_correct(entry, risk, reward):
    sig = _Sig("long", entry, entry - risk, entry + reward)
    rr = compute_rr(sig)
    # compute_rr derives risk/reward from the signal's tp/entry/sl then round()s 4dp.
    # The reference MUST use the SAME (FP-degraded) quantities: reconstructing from the
    # original reward/risk diverges at 4dp rounding boundaries because tp-entry != reward
    # in float (e.g. (1.0+1e-3)-1.0 = 9.999e-4 → ratio just under a half-ULP boundary).
    cr_risk = sig.entry_price - sig.stop_loss
    cr_reward = sig.take_profit_1 - sig.entry_price
    if cr_risk <= 0 or cr_reward <= 0:
        assert rr == 0.0
    else:
        expected = round(cr_reward / cr_risk, 4)
        assert rr == expected            # 정확 일치(동일 FP 경로) — 경계 flake 제거
        if expected > 0:
            assert rr > 0


@given(
    entry=st.floats(min_value=1.0, max_value=1e5),
    bad=st.floats(min_value=0.0, max_value=1e4),
)
@settings(deadline=None)
def test_rr_long_inverted_returns_zero(entry, bad):
    # long with stop_loss >= entry (the CLAUDE.md §0-C error case) -> 0.0
    sig = _Sig("long", entry, entry + bad, entry + 100.0)
    assert compute_rr(sig) == 0.0


@given(
    side=st.sampled_from(["long", "short", "buy", "sell", "weird", ""]),
    entry=st.floats(allow_nan=False, allow_infinity=False, min_value=-1e5, max_value=1e5),
    sl=st.floats(allow_nan=False, allow_infinity=False, min_value=-1e5, max_value=1e5),
    tp1=st.floats(allow_nan=False, allow_infinity=False, min_value=-1e5, max_value=1e5),
)
@settings(deadline=None)
def test_rr_is_never_negative(side, entry, sl, tp1):
    assert compute_rr(_Sig(side, entry, sl, tp1)) >= 0.0


# --------------------------------------------------------------------------- #
# Kelly LIVE sizer — engine/risk/risk/kelly_sizing.py (compute_kelly_size)
#
# compute_kelly_size is the function the LIVE order path calls for position
# sizing (executor.py imports it). These property + concrete tests pin its
# safety invariants across the input space (CLAUDE.md §0-C / §2 position-sizing
# safety) and the live formula value (kills b:/->* and full:/b->*b mutants on
# the order path — gaps mutmut surfaced 2026-06-08).
#
# NOTE (PIPELINE_RESTRUCTURE R3, 2026-06-13): the former engine/risk/risk/kelly.py
# (compute_kelly / recommended_risk_pct) was *reference math with a DUPLICATE
# Kelly formula and ZERO production consumers* (only tests imported it). Its
# safety/formula coverage was therefore proving invariants on dead code. That
# coverage now lives HERE on the live sizer, and kelly.py + test_kelly.py were
# removed. Read-only additions: no engine behavior is modified.
# --------------------------------------------------------------------------- #
@contextmanager
def _kelly_env(enabled="1", cap=None, fraction=None, min_sample=None):
    keys = {
        "CRYPTO_KELLY_ENABLED": enabled,
        "CRYPTO_KELLY_MAX_PCT": cap,
        "CRYPTO_KELLY_FRACTION": fraction,
        "CRYPTO_KELLY_MIN_SAMPLE": min_sample,
    }
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for k, v in keys.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        yield
    finally:
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


@given(
    # Mix finite [-10,10] with occasional inf/-inf/nan ON PURPOSE: the LIVE path is
    # pnl_r_history (executor.py), and the master invariant must hold even when history
    # carries corrupt elements (Codex S1 — sizing must never emit nan/crash on bad history).
    history=st.lists(
        st.one_of(
            st.floats(min_value=-10.0, max_value=10.0, allow_nan=False, allow_infinity=False),
            st.sampled_from([float("inf"), float("-inf"), float("nan")]),
        ),
        min_size=0, max_size=80,
    ),
    equity=st.floats(min_value=1.0, max_value=1e9, allow_nan=False, allow_infinity=False),
    cap=st.floats(min_value=1e-3, max_value=0.5),
)
@settings(deadline=None)
def test_live_sizer_risk_pct_always_within_zero_and_cap(history, equity, cap):
    """MASTER invariant: live sizer never emits risk_pct outside [0, cap].

    Drives the history-injection paths (small-sample fallback / history / negative
    edge / zero-win no-entry / invalid-equity). The metrics-injection path is
    pinned separately by the concrete + non-finite tests below.
    """
    with _kelly_env(enabled="1", cap=cap, fraction=0.5, min_sample=20):
        res = compute_kelly_size("BTCUSDT", equity, pnl_r_history=history, fallback_pct=0.02)
        c = kelly_max_pct()
    assert not math.isnan(res.risk_pct)
    assert 0.0 <= res.risk_pct <= c


def test_live_sizer_nonfinite_history_no_nan_no_crash():
    """Codex S1 (LIVE path): corrupt pnl_r_history (inf/nan) must NOT yield nan
    risk_pct or ZeroDivisionError — non-finite elements are filtered out."""
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        # inf wins among losses (was -> nan); -inf among wins (was -> ZeroDivisionError)
        r1 = compute_kelly_size("BTCUSDT", 10000.0, pnl_r_history=[float("inf")] * 10 + [-1.0] * 25)
        r2 = compute_kelly_size("BTCUSDT", 10000.0, pnl_r_history=[1.0] * 25 + [float("-inf")] * 10)
        r3 = compute_kelly_size("BTCUSDT", 10000.0, pnl_r_history=[float("nan")] * 5 + [2.0, -1.0] * 15)
        c = kelly_max_pct()
    for res in (r1, r2, r3):
        assert not math.isnan(res.risk_pct)
        assert 0.0 <= res.risk_pct <= c


@given(
    equity=st.one_of(
        st.floats(max_value=0.0, allow_nan=False, allow_infinity=False),  # <=0 incl -inf/-0
        st.just(float("nan")),
        st.just(float("inf")),
    ),
)
@settings(deadline=None)
def test_live_sizer_nonpositive_or_invalid_equity_is_zero(equity):
    """equity <= 0 / NaN / +inf -> risk_pct 0.0 (no sizing on broken equity)."""
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        res = compute_kelly_size("BTCUSDT", equity, pnl_r_history=[1.0] * 30)
    assert res.risk_pct == 0.0


@given(
    losses=st.lists(
        st.floats(min_value=-10.0, max_value=-1e-3, allow_nan=False, allow_infinity=False),
        min_size=20, max_size=60,
    ),
)
@settings(deadline=None)
def test_live_sizer_zero_wins_sufficient_sample_is_scout_floor(losses):
    """⭐P1(§a, 대표님 2026-06-29): zero-win 검증손실 → no-entry(0) 폐기 → eighth-Kelly scout 바닥.
    Kelly≠-EV 하드플로어(차단=RR<1/risk). 불변(0≤risk≤cap) 보존: scout=0.02×0.125=0.0025."""
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        res = compute_kelly_size("BTCUSDT", 10000.0, pnl_r_history=losses)
    assert math.isclose(res.risk_pct, 0.0025, rel_tol=1e-6)
    assert 0.0 <= res.risk_pct <= 0.05


def test_live_sizer_positive_edge_capped_concrete():
    # metrics p=0.6, aw=3 al=2 -> b=1.5, full_k=(1.5*0.6-0.4)/1.5=0.3333, half=0.1667, cap 0.05 -> 0.05
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        res = compute_kelly_size(
            "BTCUSDT", 10000.0, win_rate=0.6, avg_win_r=3.0, avg_loss_r=2.0, sample_size=50)
    assert res.risk_pct == 0.05                       # capped at kelly_max_pct
    assert res.full_kelly is not None and res.full_kelly > 0


def test_live_sizer_negative_edge_concrete():
    # p=0.3, aw=al=2 -> b=1.0, full_k=(1.0*0.3-0.7)/1.0 = -0.4 < 0
    # ⭐P1(§a): no-entry(0) 폐기 → eighth-Kelly scout 바닥(scout=0.02×0.125=0.0025). 불변 0≤risk≤cap.
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        res = compute_kelly_size(
            "BTCUSDT", 10000.0, win_rate=0.3, avg_win_r=2.0, avg_loss_r=2.0, sample_size=50)
    assert math.isclose(res.risk_pct, 0.0025, rel_tol=1e-6)
    assert res.full_kelly is not None and res.full_kelly <= 0


def test_live_sizer_formula_exact_uncapped():
    # cap high enough not to bind: b=1.5, full_k=(1.5*0.6-0.4)/1.5, half=full*0.5
    # Pins the LIVE formula (kills b: /->* and full: /b->*b mutants on the order path).
    with _kelly_env(enabled="1", cap=0.9, fraction=0.5, min_sample=20):
        res = compute_kelly_size(
            "BTCUSDT", 10000.0, win_rate=0.6, avg_win_r=3.0, avg_loss_r=2.0, sample_size=50)
    full = (1.5 * 0.6 - 0.4) / 1.5
    assert math.isclose(res.payoff_ratio, 1.5)
    assert math.isclose(res.full_kelly, full)
    assert math.isclose(res.risk_pct, full * 0.5)     # half-kelly, uncapped


def test_live_sizer_zero_avg_win_falls_back_safely():
    # avg_win_r == 0 (invalid metrics, <=0 boundary) -> fallback path; risk_pct stays in [0,cap].
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        res = compute_kelly_size(
            "BTCUSDT", 10000.0, win_rate=0.5, avg_win_r=0.0, avg_loss_r=1.0, sample_size=50)
        c = kelly_max_pct()
    assert res.used_fallback is True
    assert 0.0 <= res.risk_pct <= c


def test_live_sizer_full_win_rate_boundary_allowed():
    # win_rate == 1.0 (<=1 boundary) accepted -> positive edge, sized > 0 within cap.
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        res = compute_kelly_size(
            "BTCUSDT", 10000.0, win_rate=1.0, avg_win_r=2.0, avg_loss_r=1.0, sample_size=50)
        c = kelly_max_pct()
    assert res.full_kelly is not None and res.full_kelly > 0
    assert 0.0 < res.risk_pct <= c


@given(
    bad=st.sampled_from([float("inf"), float("-inf"), float("nan")]),
    which=st.sampled_from(["win_rate", "avg_win_r", "avg_loss_r"]),
)
@settings(deadline=None)
def test_live_sizer_nonfinite_metrics_falls_back_no_nan_no_crash(bad, which):
    """Codex S1: non-finite metric (inf/-inf/nan) on the metrics path must NOT
    produce risk_pct=nan or ZeroDivisionError — it falls back, staying in [0,cap]."""
    kw = {"win_rate": 0.6, "avg_win_r": 3.0, "avg_loss_r": 2.0, "sample_size": 50}
    kw[which] = bad
    with _kelly_env(enabled="1", cap=0.05, fraction=0.5, min_sample=20):
        res = compute_kelly_size("BTCUSDT", 10000.0, **kw)
        c = kelly_max_pct()
    assert not math.isnan(res.risk_pct)
    assert 0.0 <= res.risk_pct <= c
    assert res.used_fallback is True
