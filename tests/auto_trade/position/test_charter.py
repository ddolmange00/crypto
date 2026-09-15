"""S1 charter resolution — determinism, monotonicity, clamps, and the round trip.

The three checks the design imposes on itself so that "a per-position value is a deterministic
derivation, not a new free parameter" is a MECHANICAL claim rather than a promise:

1. reproducibility — the same birth geometry yields one digest (here: 100 resolutions);
2. monotonicity — every normalizer moves the thresholds in ONE declared direction (a non-monotone
   ``f`` would be a hidden degree of freedom, not a normalization);
3. degeneracy — with the normalizer at its identity the resolved value equals the book constant.
"""

from __future__ import annotations

import hashlib
import math

import pytest

from auto_trade.position.charter import (
    CHARTER_VERSION,
    CharterBook,
    charter_digest,
    deserialize_charter,
    resolve_management_charter,
    serialize_charter,
)
from auto_trade.setup.models import ExitStyle, ManagementCharterSpec, ThesisKind

# The live book values (payoff/soft/lifecycle defaults) so the assertions below are about the real
# thresholds, not a toy set.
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


def _spec(
    *,
    kind: ThesisKind = ThesisKind.CONTINUATION,
    atr: float = 50.0,
    timeframe: str = "1h",
    units: int = 3,
    kind_mult: float = 1.4,
    max_holding_seconds: int = 14400,
    breakeven_min_r: float = 1.0,
) -> ManagementCharterSpec:
    return ManagementCharterSpec(
        thesis_kind=kind,
        exit_style=ExitStyle.SWING,
        kind_giveback_mult=kind_mult,
        add_units=units,
        add_size_ratios=(1.0, 0.5, 0.25)[:units],
        thesis_timeframe=timeframe,
        thesis_atr=atr,
        atr_period=14,
        birth_regime="trend",
        max_holding_seconds=max_holding_seconds,
        breakeven_min_r=breakeven_min_r,
    )


def _resolve(*, stop: float = 100.0, entry: float = 100_000.0, boundary: float = 99_800.0, **kw):
    charter = resolve_management_charter(
        _spec(**kw),
        _BOOK,
        entry_price=entry,
        stop_distance=stop,
        invalidation_boundary=boundary,
    )
    assert charter is not None
    return charter


# ── 1. determinism ────────────────────────────────────────────────────────────────────────────────


def test_the_same_birth_geometry_resolves_to_one_digest_over_a_hundred_runs() -> None:
    digests = {
        charter_digest(
            resolve_management_charter(
                _spec(),
                _BOOK,
                entry_price=100_000.0,
                stop_distance=100.0,
                invalidation_boundary=99_800.0,
            )
        )
        for _ in range(100)
    }
    assert len(digests) == 1


def test_the_digest_is_the_sha256_of_the_stored_document() -> None:
    charter = _resolve()
    document = serialize_charter(charter)
    assert charter_digest(charter) == hashlib.sha256(document.encode()).hexdigest()


def test_a_different_birth_geometry_resolves_to_a_different_digest() -> None:
    assert charter_digest(_resolve(stop=100.0)) != charter_digest(_resolve(stop=250.0))


def test_the_charter_round_trips_through_its_json_document() -> None:
    charter = _resolve()
    assert deserialize_charter(serialize_charter(charter)) == charter
    assert charter.version == CHARTER_VERSION


# ── 2. monotonicity ───────────────────────────────────────────────────────────────────────────────


def _sweep_kappa():
    # kappa = stop / ATR, swept by widening the stop against a fixed ATR.
    return [_resolve(stop=stop) for stop in (25.0, 50.0, 100.0, 150.0, 250.0, 400.0)]


def test_kappa_rises_with_the_stop_distance() -> None:
    kappas = [charter.kappa for charter in _sweep_kappa()]
    assert all(later > earlier for earlier, later in zip(kappas, kappas[1:]))


def test_proof_r_falls_monotonically_as_the_stop_widens_in_atr_terms() -> None:
    # A tight stop must demand MORE proof (0.5R of a 0.3-ATR stop is noise, not evidence); a wide one
    # less. Non-increasing, because the clamp saturates at both ends.
    values = [charter.proof_r for charter in _sweep_kappa()]
    assert all(later <= earlier for earlier, later in zip(values, values[1:]))
    assert values[0] > values[-1]


def test_giveback_cap_and_breakeven_follow_the_same_direction_as_proof() -> None:
    caps = [charter.giveback_cap_r for charter in _sweep_kappa()]
    bes = [charter.be_earn_r for charter in _sweep_kappa()]
    assert all(later <= earlier for earlier, later in zip(caps, caps[1:]))
    assert all(later <= earlier for earlier, later in zip(bes, bes[1:]))


def test_floor_r_falls_as_the_stop_widens() -> None:
    # The census scalar the ratchet audit needs: the SAME noise floor eats less of a wider R.
    floors = [charter.floor_r for charter in _sweep_kappa()]
    assert all(later <= earlier for earlier, later in zip(floors, floors[1:]))
    assert floors[0] > 1.0  # a 0.5-ATR stop cannot ratchet at all — the measured failure mode
    # A 2%-of-price stop clears both halves of the floor comfortably; note which half binds — at a
    # 0.4% stop it is the COST floor (0.91R), not the volatility floor (0.06R), which is precisely the
    # thing "the ratchet is blocked by ATR" intuition gets wrong.
    wide = _resolve(stop=2_000.0)
    assert wide.floor_r < 0.5
    assert _resolve(stop=400.0).floor_r == pytest.approx(
        _BOOK.round_trip_cost_fraction * 100_000.0 / 400.0 * _BOOK.noise_floor_fee_mult
    )


def test_add_spacing_in_r_falls_as_the_stop_widens() -> None:
    spacings = [charter.add_ladder.spacing_r for charter in _sweep_kappa()]
    assert all(later < earlier for earlier, later in zip(spacings, spacings[1:]))


def test_rho_rises_with_the_structural_distance_to_invalidation() -> None:
    rhos = [
        _resolve(boundary=boundary).rho for boundary in (99_900.0, 99_800.0, 99_500.0, 99_000.0)
    ]
    assert all(later > earlier for earlier, later in zip(rhos, rhos[1:]))


def test_phi_rises_as_the_stop_tightens_because_cost_per_r_grows() -> None:
    phis = [_resolve(stop=stop).phi for stop in (400.0, 250.0, 100.0, 50.0)]
    assert all(later > earlier for earlier, later in zip(phis, phis[1:]))


def test_min_bars_rises_with_the_thesis_timeframe() -> None:
    # The same "3 bars" of protection delay in the units of the horizon the thesis is judged on.
    values = [_resolve(timeframe=tf).min_bars for tf in ("3m", "5m", "15m", "1h", "4h")]
    assert values == [3, 5, 15, 60, 240]
    assert all(later > earlier for earlier, later in zip(values, values[1:]))


def test_min_bars_never_falls_below_two_bars() -> None:
    # A manage-cadence-or-faster thesis must still get more than a single bar of grace.
    assert _resolve(timeframe="1m").min_bars == 2


def test_stall_bars_counts_the_declared_hold_in_thesis_bars() -> None:
    assert _resolve(timeframe="1h", max_holding_seconds=14400).stall_bars == 4
    assert _resolve(timeframe="3m", max_holding_seconds=1800).stall_bars == 10


# ── 3. degeneracy + clamps ────────────────────────────────────────────────────────────────────────


def test_at_the_reference_stop_width_every_threshold_equals_its_book_value() -> None:
    # kappa == 2 (the Turtle 2N anchor) makes g(kappa) exactly 1: the charter is then the BOOK, which
    # is what "the unit changed, not the value" has to mean.
    charter = _resolve(stop=100.0, atr=50.0)
    assert charter.kappa == pytest.approx(2.0)
    assert charter.kappa_scale == pytest.approx(1.0)
    assert charter.proof_r == pytest.approx(_BOOK.proof_r)
    assert charter.giveback_cap_r == pytest.approx(_BOOK.giveback_cap_r)
    assert charter.be_earn_r == pytest.approx(_BOOK.be_earn_r)


def test_proof_r_stays_inside_its_declared_band() -> None:
    for stop in (1.0, 10.0, 100.0, 1_000.0, 100_000.0):
        charter = _resolve(stop=stop, entry=1_000_000.0, boundary=999_000.0)
        assert 0.25 <= charter.proof_r <= 1.0
        assert 0.6 <= charter.kappa_scale <= 1.6


def test_breakeven_always_outranks_proof() -> None:
    # S1-prime makes BE a scenario declaration rather than a kappa-derived proof multiple.
    for stop in (5.0, 25.0, 100.0, 400.0, 5_000.0):
        charter = _resolve(stop=stop)
        assert charter.be_earn_r == pytest.approx(1.0)
    assert _resolve(breakeven_min_r=0.4).be_earn_r == pytest.approx(0.4)
    assert _resolve(breakeven_min_r=2.4).be_earn_r == pytest.approx(2.4)


def test_the_giveback_ladder_tightens_with_achieved_profit() -> None:
    charter = _resolve()
    peaks = [peak for peak, _ in charter.giveback_ladder]
    caps = [cap for _, cap in charter.giveback_ladder]
    assert peaks == [
        pytest.approx(charter.proof_r),
        pytest.approx(2 * charter.proof_r),
        pytest.approx(4 * charter.proof_r),
    ]
    assert caps[0] == pytest.approx(charter.giveback_cap_r)
    # STRICTLY decreasing here because this charter sits at the anchor (kappa 2 -> the birth cap is
    # 1.0 ATR, twice the noise buffer), so the S2 ATR floor does not bind on any rung. At a tighter
    # kappa the floor legitimately FLATTENS rungs (never inverts them) — asserted in
    # ``test_charter_thresholds.py`` alongside the coherence constraint itself.
    assert all(later < earlier for earlier, later in zip(caps, caps[1:]))


def test_the_add_ladder_is_anti_martingale_and_declares_its_risk_budget() -> None:
    charter = _resolve(units=3)
    ladder = charter.add_ladder
    assert ladder.size_ratios == (1.0, 0.5, 0.25)
    assert ladder.total_risk_r == pytest.approx(1.5)  # 3 units x 0.5 R of Turtle roll-up
    assert ladder.spacing_atr_mult == pytest.approx(0.5)
    assert ladder.favorable_ceiling_r == pytest.approx(
        charter.proof_r + charter.giveback_cap_r
    )


def test_the_barrier_bank_threshold_keeps_its_ratio_to_proof() -> None:
    charter = _resolve()
    assert charter.barrier_bank_min_favorable_r == pytest.approx(charter.proof_r * 0.6)


# ── shrinkage + fail-closed ───────────────────────────────────────────────────────────────────────


def test_the_thesis_kind_multiplier_is_inert_until_a_sample_source_exists() -> None:
    # Declared 1.4 (continuation) vs 0.6 (fade), but with zero closed samples the shrinkage estimate
    # is the GLOBAL value, so no threshold moves by category yet — the design's own §7.1 correction.
    tolerant = _resolve(kind=ThesisKind.CONTINUATION, kind_mult=1.4)
    strict = _resolve(kind=ThesisKind.MEAN_REVERSION, kind_mult=0.6, units=1)
    assert tolerant.giveback_cap_r == pytest.approx(strict.giveback_cap_r)
    assert tolerant.kind_giveback_mult == 1.4
    assert strict.kind_giveback_mult == 0.6
    assert tolerant.kind_giveback_sample_count == 0


def test_a_nonzero_sample_count_refuses_to_invent_a_credibility_constant() -> None:
    with pytest.raises(ValueError, match="credibility constant"):
        resolve_management_charter(
            _spec(),
            _BOOK,
            entry_price=100_000.0,
            stop_distance=100.0,
            invalidation_boundary=99_800.0,
            kind_sample_count=25,
        )


@pytest.mark.parametrize(
    "entry, stop, boundary",
    [
        (0.0, 100.0, 99_800.0),
        (100_000.0, 0.0, 99_800.0),
        (100_000.0, -1.0, 99_800.0),
        (100_000.0, 100.0, 0.0),
        (math.nan, 100.0, 99_800.0),
        (100_000.0, math.inf, 99_800.0),
    ],
)
def test_unusable_birth_geometry_yields_no_charter_instead_of_a_fabricated_one(
    entry, stop, boundary
) -> None:
    assert (
        resolve_management_charter(
            _spec(),
            _BOOK,
            entry_price=entry,
            stop_distance=stop,
            invalidation_boundary=boundary,
        )
        is None
    )


def test_a_range_born_position_may_declare_zero_add_units() -> None:
    charter = _resolve(units=0)
    assert charter.add_ladder.units == 0
    assert charter.add_ladder.size_ratios == ()
    assert charter.add_ladder.total_risk_r == 0.0


def test_the_book_refuses_incoherent_constants() -> None:
    with pytest.raises(ValueError):
        CharterBook(
            proof_r=0.0,
            giveback_cap_r=0.5,
            be_earn_r=1.0,
            min_bars_before_breakeven=3,
            noise_floor_atr_mult=0.5,
            noise_floor_fee_mult=3.0,
            round_trip_cost_fraction=0.0012,
            manage_timeframe_seconds=180,
        )
    with pytest.raises(ValueError):
        CharterBook(
            proof_r=0.5,
            giveback_cap_r=0.5,
            be_earn_r=1.0,
            min_bars_before_breakeven=0,
            noise_floor_atr_mult=0.5,
            noise_floor_fee_mult=3.0,
            round_trip_cost_fraction=0.0012,
            manage_timeframe_seconds=180,
        )
