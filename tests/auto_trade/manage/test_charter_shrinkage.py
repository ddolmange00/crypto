"""M-C: the charter's category multiplier becomes a MEASURED shrinkage estimate.

The seam existed since S1 (``kind_sample_count`` + ``_shrinkage_weight``) but refused to run: any
non-zero count raised because no credibility constant ``k`` was declared. This slice supplies the
MEASURED k (``learn/calibration.derive_shrinkage_k``) and the MEASURED ``h_raw``
(``learn/excursion_stats.giveback_mult_raw``) — so what these tests must pin down is that the
degenerate arm did NOT move, that the wired arm moves in exactly one declared direction, and that a
noisy coefficient still cannot walk the cap away.
"""

from __future__ import annotations

import pytest

from auto_trade.manage.charter import (
    kappa_scale_for,
    CharterBook,
    charter_digest,
    resolve_management_charter,
    validate_charter,
)
from auto_trade.scenario.models import ExitStyle, ManagementCharterSpec, ThesisKind

# The live book values, so every assertion is about the real thresholds.
_BOOK = CharterBook(
    proof_r=0.5,
    giveback_cap_r=0.5,
    be_earn_r=1.0,
    min_bars_before_breakeven=3,
    noise_floor_atr_mult=0.5,
    noise_floor_fee_mult=1.0 / 0.33,
    round_trip_cost_fraction=0.0012,
    manage_timeframe_seconds=180,
)


def _spec(*, kind_mult: float = 1.4) -> ManagementCharterSpec:
    return ManagementCharterSpec(
        thesis_kind=ThesisKind.CONTINUATION,
        exit_style=ExitStyle.SWING,
        kind_giveback_mult=kind_mult,
        add_units=3,
        add_size_ratios=(1.0, 0.5, 0.25),
        thesis_timeframe="1h",
        thesis_atr=50.0,
        atr_period=14,
        birth_regime="trend",
        max_holding_seconds=14400,
    )


def _resolve(**kwargs):
    charter = resolve_management_charter(
        _spec(),
        _BOOK,
        entry_price=100_000.0,
        stop_distance=100.0,  # kappa = 2.0 = the Turtle anchor -> kappa_scale == 1.0
        invalidation_boundary=99_800.0,
        **kwargs,
    )
    assert charter is not None
    return charter


# ── the degenerate arm must not have moved ───────────────────────────────────────────────────────


def test_no_coefficient_source_resolves_the_pre_slice_charter_byte_for_byte():
    baseline = _resolve()
    assert charter_digest(_resolve(kind_sample_count=0)) == charter_digest(baseline)
    assert charter_digest(
        _resolve(kind_sample_count=0, kind_credibility_k=150.0)
    ) == charter_digest(baseline)
    # A measurement with ZERO weight cannot change the document either — the recorded h_raw is the
    # coefficient that actually produced the cap, which at n = 0 is the spec's prior.
    assert charter_digest(
        _resolve(kind_sample_count=0, measured_giveback_mult=1.9)
    ) == charter_digest(baseline)
    assert baseline.giveback_cap_r == pytest.approx(_BOOK.giveback_cap_r)
    assert baseline.kind_giveback_mult == pytest.approx(1.4)


def test_a_sample_count_without_a_measured_k_still_fails_loudly():
    # The S1 guarantee is preserved verbatim: evidence without credibility is refused, never
    # silently weighted with a number somebody liked.
    with pytest.raises(ValueError, match="credibility constant"):
        _resolve(kind_sample_count=25)
    with pytest.raises(ValueError, match="credibility constant"):
        _resolve(kind_sample_count=25, kind_credibility_k=0.0)


def test_a_non_positive_measured_multiplier_is_refused():
    for bad in (0.0, -1.0, float("nan")):
        with pytest.raises(ValueError):
            _resolve(
                kind_sample_count=3,
                kind_credibility_k=150.0,
                measured_giveback_mult=bad,
            )


# ── the wired arm ────────────────────────────────────────────────────────────────────────────────


def test_the_measured_coefficient_moves_the_cap_by_exactly_the_credibility_weight():
    # h = 1 + (h_raw - 1) * n/(n+k) with n = 3, k = 150 -> w = 3/153.
    weight = 3.0 / 153.0
    expected = _BOOK.giveback_cap_r * (1.0 + (1.5 - 1.0) * weight)
    charter = _resolve(
        kind_sample_count=3, kind_credibility_k=150.0, measured_giveback_mult=1.5
    )
    assert charter.giveback_cap_r == pytest.approx(expected)
    # ...and the DOCUMENT records which coefficient produced it (the measured one won here).
    assert charter.kind_giveback_mult == pytest.approx(1.5)
    assert charter.kind_giveback_sample_count == 3
    # A tiny sample must barely move it: the whole point of shrinkage.
    assert charter.giveback_cap_r < _BOOK.giveback_cap_r * 1.02


def test_more_evidence_moves_the_cap_further_toward_the_measurement():
    small = _resolve(
        kind_sample_count=3, kind_credibility_k=150.0, measured_giveback_mult=1.5
    )
    large = _resolve(
        kind_sample_count=300, kind_credibility_k=150.0, measured_giveback_mult=1.5
    )
    assert _BOOK.giveback_cap_r < small.giveback_cap_r < large.giveback_cap_r
    # Monotone in ONE direction only — a tolerant measurement never tightens the cap.
    tight = _resolve(
        kind_sample_count=300, kind_credibility_k=150.0, measured_giveback_mult=0.5
    )
    assert tight.giveback_cap_r < _BOOK.giveback_cap_r


def test_a_runaway_coefficient_is_clamped_to_the_kappa_scale_band():
    # A censored / noisy quantile must not be able to walk the cap away: the multiplier saturates in
    # the SAME [_G_MIN, _G_MAX] = [0.6, 1.6] band kappa_scale uses (no new constant was invented).
    wide = _resolve(
        kind_sample_count=100, kind_credibility_k=1.0, measured_giveback_mult=50.0
    )
    assert wide.giveback_cap_r == pytest.approx(_BOOK.giveback_cap_r * 1.6)
    narrow = _resolve(
        kind_sample_count=100, kind_credibility_k=1.0, measured_giveback_mult=0.001
    )
    assert narrow.giveback_cap_r == pytest.approx(_BOOK.giveback_cap_r * 0.6)


def test_a_measured_charter_still_satisfies_every_reader_side_invariant():
    for measured, count, k in (
        (1.5, 3, 150.0),
        (0.5, 300, 150.0),
        (50.0, 100, 1.0),
        (0.001, 100, 1.0),
    ):
        charter = _resolve(
            kind_sample_count=count,
            kind_credibility_k=k,
            measured_giveback_mult=measured,
        )
        assert (
            validate_charter(
                charter, noise_floor_atr_mult=_BOOK.noise_floor_atr_mult
            )
            is None
        )
        # The ladder is still non-increasing and still floored at the trail's ATR noise buffer.
        caps = [cap for _, cap in charter.giveback_ladder]
        assert caps == sorted(caps, reverse=True)
        assert min(caps) >= _BOOK.noise_floor_atr_mult / charter.kappa - 1e-12


def test_the_measured_cap_never_sinks_below_the_atr_noise_floor():
    # kappa 0.5 (a policy-floor stop) -> noise floor 1.0 R, far above any shrunk cap: the floor, not
    # the coefficient, decides — the coefficient may never classify the system's own noise as
    # exhaustion.
    charter = resolve_management_charter(
        _spec(),
        _BOOK,
        entry_price=100_000.0,
        stop_distance=25.0,  # kappa = 0.5
        invalidation_boundary=99_800.0,
        kind_sample_count=100,
        kind_credibility_k=1.0,
        measured_giveback_mult=0.001,
    )
    assert charter is not None
    assert charter.giveback_cap_r == pytest.approx(
        _BOOK.noise_floor_atr_mult / charter.kappa
    )


# ── g(kappa) has ONE definition shared with the excursion census (κ 정규화 분모, 2026-09-06) ──


def test_kappa_scale_for_is_the_charters_own_stop_width_reunitization():
    # 2 ATR = the Turtle anchor -> 1.0; a 4 ATR stop -> 0.5 clamped to the band floor 0.6;
    # a 1 ATR stop -> 2.0 clamped to the band ceiling 1.6.
    assert kappa_scale_for(2.0) == pytest.approx(1.0)
    assert kappa_scale_for(4.0) == pytest.approx(0.6)
    assert kappa_scale_for(1.0) == pytest.approx(1.6)
    assert kappa_scale_for(0.5) == pytest.approx(1.6)
    for bad in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="kappa"):
            kappa_scale_for(bad)


def test_the_charter_applies_exactly_the_shared_kappa_scale():
    """The census divides each give-back by ``kappa_scale_for(charter_kappa)``; the charter must
    multiply by the SAME function of the SAME kappa, or κ is applied a fractional number of times."""
    charter = _resolve()
    assert charter.kappa_scale == pytest.approx(kappa_scale_for(charter.kappa))
    tight = resolve_management_charter(
        _spec(),
        _BOOK,
        entry_price=100_000.0,
        stop_distance=50.0,  # kappa = 1.0 -> 1.6
        invalidation_boundary=99_900.0,
    )
    assert tight is not None
    assert tight.kappa_scale == pytest.approx(kappa_scale_for(1.0)) == pytest.approx(1.6)
