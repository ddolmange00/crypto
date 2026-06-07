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

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from engine.execution.executor import _resolve_combined_mult_clamp
from engine.execution.setup_quality_gate import compute_rr
from engine.risk.kelly import compute_kelly, recommended_risk_pct


# --------------------------------------------------------------------------- #
# combined_mult clamp (IMP-378) — engine/execution/executor.py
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
# Kelly sizing — engine/risk/kelly.py
# --------------------------------------------------------------------------- #
@given(
    win_rate=st.floats(min_value=0.0, max_value=1.0),
    avg_win=st.floats(min_value=1e-6, max_value=100.0),
    avg_loss=st.floats(min_value=1e-6, max_value=100.0),
)
@settings(deadline=None)
def test_kelly_half_is_full_over_two(win_rate, avg_win, avg_loss):
    k = compute_kelly(win_rate, avg_win, avg_loss, sample_size=50)
    assert k is not None
    assert math.isclose(k.half_kelly, k.full_kelly / 2.0, rel_tol=1e-9, abs_tol=1e-12)
    assert math.isclose(k.payoff_ratio, avg_win / avg_loss, rel_tol=1e-9)


@given(
    win_rate=st.floats(min_value=0.0, max_value=1.0),
    avg_win=st.floats(min_value=1e-6, max_value=100.0),
    avg_loss=st.floats(min_value=1e-6, max_value=100.0),
    cap=st.floats(min_value=1e-4, max_value=0.5),
)
@settings(deadline=None)
def test_recommended_risk_pct_always_within_zero_and_cap(win_rate, avg_win, avg_loss, cap):
    k = compute_kelly(win_rate, avg_win, avg_loss, sample_size=50)
    assume(k is not None)
    r = recommended_risk_pct(k, cap_pct=cap)
    assert 0.0 <= r <= cap


@given(
    win_rate=st.floats(min_value=1.1, max_value=5.0),
    avg_win=st.floats(min_value=1e-6, max_value=100.0),
    avg_loss=st.floats(min_value=1e-6, max_value=100.0),
)
@settings(deadline=None)
def test_kelly_rejects_invalid_win_rate(win_rate, avg_win, avg_loss):
    assert compute_kelly(win_rate, avg_win, avg_loss) is None


# --------------------------------------------------------------------------- #
# Reward/Risk — engine/execution/setup_quality_gate.py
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
# Concrete-value regression tests — close gaps surfaced by mutation testing
# (mutmut on engine/risk/kelly.py, 2026-06-08). The structural property tests
# above did NOT pin the Kelly *formula value*: a `full = (b*p - q) / b -> * b`
# mutant and a `b = aw/al -> aw*al` mutant survived. These pin the math so a
# flipped operator in the sizing formula is caught.
# --------------------------------------------------------------------------- #
def test_kelly_formula_exact_value():
    # payoff b = avg_win/avg_loss = 1.5, p = 0.6, q = 0.4
    k = compute_kelly(0.6, 3.0, 2.0, sample_size=50)
    assert k is not None
    assert math.isclose(k.payoff_ratio, 1.5)                    # kills b: / -> *
    assert math.isclose(k.full_kelly, (1.5 * 0.6 - 0.4) / 1.5)  # kills full: /b -> *b
    assert math.isclose(k.half_kelly, k.full_kelly / 2.0)


def test_kelly_rejects_zero_avg_win_and_allows_full_win_rate():
    assert compute_kelly(0.5, 0.0, 1.0) is None      # avg_win_r == 0 rejected (<= 0 boundary)
    assert compute_kelly(1.0, 2.0, 1.0) is not None  # win_rate == 1.0 allowed (<= 1 boundary)


def test_recommended_risk_pct_default_cap_is_two_percent():
    k = compute_kelly(0.9, 5.0, 1.0, sample_size=50)  # half_kelly ~0.44 >> default cap
    assert k is not None
    assert recommended_risk_pct(k) == 0.02            # pins default cap_pct = 0.02
