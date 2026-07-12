"""Property-based tests for safety-critical numeric invariants (Tier-2, 2026-06-08).

CLAUDE.md §0-C lists logic errors that must never occur — e.g. `stop_loss > entry`
for a long, `tp1 < entry` for a long, `rr_ratio < 0`, and (E6) the single-Kelly
sizing fraction escaping its clamped [0, cap] window. Unit tests check a few
points; these Hypothesis tests check the *invariant across the whole input space*
on the real functions.

These tests are read-only additions — they import and exercise existing engine
functions, they do not modify any engine behavior.
"""
from __future__ import annotations

import math

from hypothesis import given, settings
from hypothesis import strategies as st

from engine.execute.execution.setup_quality_gate import compute_rr
from trade.entry.kelly_sizing import kelly_fraction, kelly_fraction_from_rr, kelly_max_pct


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
# Single Kelly sizer — trade/entry/kelly_sizing.py (kelly_fraction_from_rr)
#
# E6 (2026-07-12, 백서 04 §2-3③): the 11-factor size product was replaced by a
# single Kelly fraction f = (rr·p − (1−p)) / rr, b = planned RR, p = shrunk
# win_prior. The LIVE order path clamps `clamp(fraction · f, 0, cap)` in
# Executor._compute_size_mult. These property + concrete tests pin the formula
# and the master clamp invariant (CLAUDE.md §0-C / §2 position-sizing safety).
# --------------------------------------------------------------------------- #
def _clamped_size_pct(rr, p, fraction, cap):
    """LIVE clamp mirror (Executor._compute_size_mult): clamp(fraction·f, 0, cap)."""
    return min(max(fraction * kelly_fraction_from_rr(rr, p), 0.0), cap)


@given(
    rr=st.floats(min_value=0.1, max_value=50.0, allow_nan=False, allow_infinity=False),
    p=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    fraction=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    cap=st.floats(min_value=1e-3, max_value=0.5, allow_nan=False, allow_infinity=False),
)
@settings(deadline=None)
def test_size_pct_always_within_zero_and_cap(rr, p, fraction, cap):
    """MASTER invariant: clamped size_pct never escapes [0, cap] and is never NaN,
    across the whole (rr, p, fraction) input space (floor=0 tail included)."""
    size_pct = _clamped_size_pct(rr, p, fraction, cap)
    assert not math.isnan(size_pct)
    assert 0.0 <= size_pct <= cap


@given(
    rr=st.floats(min_value=0.1, max_value=50.0, allow_nan=False, allow_infinity=False),
    p=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
@settings(deadline=None)
def test_positive_ev_implies_nonnegative_kelly(rr, p):
    """EV≥0 ⇒ f≥0 (positive-edge → positive size). f = EV_geo / rr where
    EV_geo = p·rr − (1−p). Sign of f matches sign of EV_geo (rr>0)."""
    f = kelly_fraction_from_rr(rr, p)
    ev_geo = p * rr - (1.0 - p)
    if ev_geo >= 0:
        assert f >= -1e-12
    else:
        assert f < 0.0            # −EV tail → negative raw f → clamped to 0 (floor)


def test_negative_ev_tail_clamps_to_zero_floor():
    """floor=0: low-RR / low-p (−EV geometric) → clamped size_pct == 0 (skip).
    e.g. rr=0.5, p=0.505 → f = (0.5·0.505 − 0.495)/0.5 = −0.485 < 0 → 0."""
    f = kelly_fraction_from_rr(0.5, 0.505)
    assert f < 0.0
    assert _clamped_size_pct(0.5, 0.505, kelly_fraction(), kelly_max_pct()) == 0.0


def test_kelly_formula_exact():
    """Pin the LIVE formula f = (rr·p − (1−p)) / rr (kills b:/->* and (1-p) mutants).
    rr=2, p=0.6 → (2·0.6 − 0.4)/2 = 0.8/2 = 0.4."""
    assert math.isclose(kelly_fraction_from_rr(2.0, 0.6), (2.0 * 0.6 - 0.4) / 2.0)
    assert math.isclose(kelly_fraction_from_rr(1.0, 0.55), (1.0 * 0.55 - 0.45) / 1.0)
    # p=1 (certain win) → f=1 ; p=0 (certain loss) → f=−1/rr
    assert math.isclose(kelly_fraction_from_rr(3.0, 1.0), 1.0)
    assert math.isclose(kelly_fraction_from_rr(3.0, 0.0), -1.0 / 3.0)


@given(
    rr=st.floats(min_value=0.1, max_value=50.0, allow_nan=False, allow_infinity=False),
    p_lo=st.floats(min_value=0.0, max_value=0.9, allow_nan=False, allow_infinity=False),
    dp=st.floats(min_value=1e-3, max_value=0.1, allow_nan=False, allow_infinity=False),
)
@settings(deadline=None)
def test_kelly_monotone_increasing_in_p(rr, p_lo, dp):
    """f is strictly increasing in p (higher win prob → larger Kelly fraction)."""
    p_hi = min(1.0, p_lo + dp)
    assert kelly_fraction_from_rr(rr, p_hi) >= kelly_fraction_from_rr(rr, p_lo)


@given(
    rr=st.sampled_from([None, 0.0, -1.0, float("nan"), float("inf"), float("-inf")]),
    p=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
@settings(deadline=None)
def test_kelly_invalid_rr_is_zero_no_crash(rr, p):
    """rr None / ≤0 / non-finite (coord unavailable) → f = 0.0 (flat fallback handles),
    never NaN / never a crash."""
    f = kelly_fraction_from_rr(rr, p)
    assert f == 0.0


@given(
    rr=st.floats(min_value=0.1, max_value=50.0, allow_nan=False, allow_infinity=False),
    p=st.sampled_from([float("nan"), float("inf"), float("-inf"), -0.5, 1.5, 99.0]),
)
@settings(deadline=None)
def test_kelly_out_of_range_p_is_clamped_or_zero(rr, p):
    """p out of [0,1] clamped to [0,1]; non-finite p → 0.0. Never NaN."""
    f = kelly_fraction_from_rr(rr, p)
    assert not math.isnan(f)
    if not math.isfinite(p):
        assert f == 0.0
    else:
        # p clamped to [0,1] → f in [−1/rr, 1]
        assert -1.0 / rr - 1e-12 <= f <= 1.0 + 1e-12
