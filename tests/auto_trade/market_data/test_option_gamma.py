"""GEX arithmetic: sign convention, flip level, max pain, walls, exclusion, freshness.

Every expectation here is re-derived from the closed form in the module docstring rather than
snapshotted from an implementation run, so a silent formula drift fails instead of re-baselining.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.option_gamma import (
    GEX_ANCHOR_KIND,
    MAX_PAIN_ANCHOR_KIND,
    SIGN_CONVENTION,
    OptionChain,
    OptionQuote,
    black76_gamma,
    build_gamma_profile,
    grade_chain_freshness,
)
from auto_trade.market_data.us_session import MacroFreshness
from auto_trade.strategies.models import AnchorKind


NOW = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)
SPOT = 60_000.0
YEAR = 365.0 * 24.0 * 3600.0


def _quote(
    *,
    option_type: str,
    strike: float,
    days: float = 30.0,
    open_interest: float = 100.0,
    forward: float = SPOT,
    implied_vol: float = 0.50,
    rate: float = 0.0,
    contract_size: float = 1.0,
    name: str | None = None,
) -> OptionQuote:
    return OptionQuote(
        instrument_name=name or f"BTC-{int(days)}D-{int(strike)}-{option_type[0].upper()}",
        option_type=option_type,
        strike=strike,
        expiry=NOW + timedelta(days=days),
        open_interest=open_interest,
        contract_size=contract_size,
        forward_price=forward,
        implied_vol=implied_vol,
        interest_rate=rate,
    )


def _chain(quotes, *, spot: float = SPOT, snapshot_at: datetime | None = None) -> OptionChain:
    return OptionChain(
        currency="BTC",
        spot=spot,
        quotes=tuple(quotes),
        snapshot_at=snapshot_at or (NOW - timedelta(seconds=30)),
    )


def _repriced(quotes, *, factor: float) -> OptionChain:
    """The same chain observed at ``spot × factor``.

    Each expiry's forward moves WITH spot (the basis is held constant in relative terms) — the
    identical model the flip scan uses, so a crossing found by the scan must be reproducible by
    building the chain at that level and reading ``gex_total`` directly.
    """
    return _chain(
        [
            OptionQuote(
                instrument_name=quote.instrument_name,
                option_type=quote.option_type,
                strike=quote.strike,
                expiry=quote.expiry,
                open_interest=quote.open_interest,
                contract_size=quote.contract_size,
                forward_price=quote.forward_price * factor,
                implied_vol=quote.implied_vol,
                interest_rate=quote.interest_rate,
            )
            for quote in quotes
        ],
        spot=SPOT * factor,
    )


# -- Black-76 gamma -----------------------------------------------------------------


def test_black76_gamma_matches_the_closed_form() -> None:
    forward, strike, tenor, vol, rate = 60_000.0, 62_000.0, 30.0 / 365.0, 0.55, 0.03
    vol_time = vol * math.sqrt(tenor)
    d1 = (math.log(forward / strike) + 0.5 * vol * vol * tenor) / vol_time
    expected = (
        math.exp(-rate * tenor)
        * math.exp(-0.5 * d1 * d1)
        / math.sqrt(2 * math.pi)
        / (forward * vol_time)
    )
    assert black76_gamma(
        forward=forward, strike=strike, tenor_years=tenor, implied_vol=vol, rate=rate
    ) == pytest.approx(expected)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"forward": 0.0, "strike": 60_000.0, "tenor_years": 0.1, "implied_vol": 0.5},
        {"forward": 60_000.0, "strike": 0.0, "tenor_years": 0.1, "implied_vol": 0.5},
        {"forward": 60_000.0, "strike": 60_000.0, "tenor_years": 0.0, "implied_vol": 0.5},
        {"forward": 60_000.0, "strike": 60_000.0, "tenor_years": 0.1, "implied_vol": 0.0},
    ],
)
def test_black76_gamma_degenerate_inputs_contribute_zero_without_raising(kwargs) -> None:
    assert black76_gamma(**kwargs) == 0.0


def test_atm_gamma_is_the_chain_maximum() -> None:
    """Sanity anchor: gamma peaks near the money, so a far-OTM strike must weigh far less."""
    atm = black76_gamma(forward=SPOT, strike=SPOT, tenor_years=0.08, implied_vol=0.5)
    otm = black76_gamma(forward=SPOT, strike=SPOT * 2.0, tenor_years=0.08, implied_vol=0.5)
    assert atm > otm > 0.0


# -- signed GEX + declared convention ----------------------------------------------


def test_matched_call_and_put_cancel_in_the_signed_total_but_not_in_the_magnitude() -> None:
    """The convention is calls(+) / puts(−): an identical pair nets to zero, magnitude doubles."""
    profile = build_gamma_profile(
        _chain([_quote(option_type="call", strike=SPOT), _quote(option_type="put", strike=SPOT)]),
        now=NOW,
    )
    assert profile is not None
    assert profile.gex_total == pytest.approx(0.0, abs=1e-6)
    single = build_gamma_profile(_chain([_quote(option_type="call", strike=SPOT)]), now=NOW)
    assert single is not None
    assert profile.gamma_notional_total == pytest.approx(2.0 * single.gamma_notional_total)
    assert profile.sign_convention == SIGN_CONVENTION


def test_gex_total_equals_the_hand_computed_formula() -> None:
    quote = _quote(option_type="call", strike=SPOT, days=30.0, open_interest=250.0)
    tenor = 30.0 * 24.0 * 3600.0 / YEAR
    gamma = black76_gamma(
        forward=SPOT, strike=SPOT, tenor_years=tenor, implied_vol=0.50, rate=0.0
    )
    expected = gamma * 250.0 * 1.0 * SPOT * SPOT * 0.01
    profile = build_gamma_profile(_chain([quote]), now=NOW)
    assert profile is not None
    assert profile.gex_total == pytest.approx(expected)
    assert profile.gamma_notional_total == pytest.approx(expected)


def test_put_dominance_is_negative_and_call_dominance_positive() -> None:
    puts = build_gamma_profile(
        _chain([_quote(option_type="put", strike=SPOT, open_interest=500.0)]), now=NOW
    )
    calls = build_gamma_profile(
        _chain([_quote(option_type="call", strike=SPOT, open_interest=500.0)]), now=NOW
    )
    assert puts is not None and calls is not None
    assert puts.gex_total < 0.0 < calls.gex_total
    assert puts.gamma_notional_total > 0.0 and calls.gamma_notional_total > 0.0


def test_gex_scales_linearly_with_open_interest_and_contract_size() -> None:
    base = build_gamma_profile(
        _chain([_quote(option_type="call", strike=SPOT, open_interest=100.0)]), now=NOW
    )
    doubled_oi = build_gamma_profile(
        _chain([_quote(option_type="call", strike=SPOT, open_interest=200.0)]), now=NOW
    )
    doubled_size = build_gamma_profile(
        _chain(
            [_quote(option_type="call", strike=SPOT, open_interest=100.0, contract_size=2.0)]
        ),
        now=NOW,
    )
    assert base is not None and doubled_oi is not None and doubled_size is not None
    assert doubled_oi.gex_total == pytest.approx(2.0 * base.gex_total)
    assert doubled_size.gex_total == pytest.approx(2.0 * base.gex_total)


# -- gamma flip -------------------------------------------------------------------


def test_gamma_flip_sits_between_put_and_call_dominance_and_the_sign_changes_across_it() -> None:
    """Puts stacked below spot, calls above: signed GEX must cross zero between the two."""
    quotes = [
        _quote(option_type="put", strike=SPOT * 0.90, open_interest=800.0),
        _quote(option_type="call", strike=SPOT * 1.10, open_interest=800.0),
    ]
    profile = build_gamma_profile(_chain(quotes), now=NOW)
    assert profile is not None
    flip = profile.gamma_flip_level
    assert flip is not None
    assert SPOT * 0.90 < flip < SPOT * 1.10
    # Below the flip the chain is put-dominated (negative), above it call-dominated (positive).
    # Re-observed at those levels (forwards move with spot), the reported crossing must hold.
    below = build_gamma_profile(_repriced(quotes, factor=flip / SPOT * 0.97), now=NOW)
    above = build_gamma_profile(_repriced(quotes, factor=flip / SPOT * 1.03), now=NOW)
    assert below is not None and above is not None
    assert below.gex_total < 0.0 < above.gex_total


def test_gamma_flip_is_none_when_the_window_holds_no_crossing() -> None:
    """A calls-only chain is positive everywhere — the honest answer is "no reading", not 0.0."""
    profile = build_gamma_profile(
        _chain(
            [
                _quote(option_type="call", strike=SPOT * 0.8, name="C1"),
                _quote(option_type="call", strike=SPOT * 1.2, name="C2"),
            ]
        ),
        now=NOW,
    )
    assert profile is not None
    assert profile.gamma_flip_level is None


def test_gamma_flip_picks_the_crossing_nearest_to_spot() -> None:
    """Two crossings exist (put wall far below, put wall far above); the near one is the level."""
    quotes = [
        _quote(option_type="put", strike=SPOT * 0.75, open_interest=900.0, name="P_LOW"),
        _quote(option_type="call", strike=SPOT * 1.02, open_interest=900.0, name="C_NEAR"),
        _quote(option_type="put", strike=SPOT * 1.25, open_interest=900.0, name="P_HIGH"),
    ]
    profile = build_gamma_profile(_chain(quotes), now=NOW)
    assert profile is not None
    flip = profile.gamma_flip_level
    assert flip is not None
    assert abs(flip - SPOT) < 0.25 * SPOT


# -- max pain ----------------------------------------------------------------------


def test_max_pain_minimizes_intrinsic_payout_of_the_nearest_expiry() -> None:
    near = [
        _quote(option_type="call", strike=50_000.0, days=1.0, open_interest=10.0, name="C50"),
        _quote(option_type="put", strike=70_000.0, days=1.0, open_interest=10.0, name="P70"),
        _quote(option_type="call", strike=60_000.0, days=1.0, open_interest=1.0, name="C60"),
    ]
    far = [_quote(option_type="call", strike=100_000.0, days=90.0, open_interest=9_999.0, name="CFAR")]
    profile = build_gamma_profile(_chain(near + far), now=NOW)
    assert profile is not None
    # pain(K) over the near cohort's listed strikes {50k, 60k, 70k}:
    #   50k -> 10*0 + 10*20000 + 1*0        = 200_000
    #   60k -> 10*10000 + 10*10000 + 1*0    = 200_000
    #   70k -> 10*20000 + 10*0 + 1*10000    = 210_000
    # 50k and 60k tie; argmin scans ascending strikes and keeps the first ⇒ 50k.
    assert profile.max_pain == pytest.approx(50_000.0)
    assert profile.max_pain_expiry == NOW + timedelta(days=1.0)
    assert profile.max_pain_open_interest == pytest.approx(21.0)
    # The far expiry's huge OI must NOT leak into a nearest-expiry pin reading.
    assert profile.expiry_count == 2


def test_max_pain_expiry_is_the_nearest_not_the_largest() -> None:
    profile = build_gamma_profile(
        _chain(
            [
                _quote(option_type="put", strike=55_000.0, days=2.0, open_interest=1.0, name="P_NEAR"),
                _quote(option_type="put", strike=40_000.0, days=60.0, open_interest=5_000.0, name="P_FAR"),
            ]
        ),
        now=NOW,
    )
    assert profile is not None
    assert profile.max_pain_expiry == NOW + timedelta(days=2.0)
    assert profile.max_pain == pytest.approx(55_000.0)


# -- walls -------------------------------------------------------------------------


def test_walls_rank_strikes_by_open_interest_and_split_the_two_sides() -> None:
    quotes = [
        _quote(option_type="call", strike=70_000.0, open_interest=400.0, name="C70"),
        _quote(option_type="put", strike=70_000.0, open_interest=100.0, name="P70"),
        _quote(option_type="put", strike=50_000.0, open_interest=300.0, name="P50"),
        _quote(option_type="call", strike=80_000.0, open_interest=50.0, name="C80"),
    ]
    profile = build_gamma_profile(_chain(quotes), now=NOW, wall_count=2)
    assert profile is not None
    assert [wall.strike for wall in profile.walls] == [70_000.0, 50_000.0]
    top = profile.walls[0]
    assert top.call_open_interest == pytest.approx(400.0)
    assert top.put_open_interest == pytest.approx(100.0)
    assert top.total_open_interest == pytest.approx(500.0)
    assert top.gamma_notional > 0.0
    # Sided walls: the biggest call OI at/above spot, the biggest put OI at/below it.
    assert profile.call_wall == pytest.approx(70_000.0)
    assert profile.put_wall == pytest.approx(50_000.0)


def test_a_same_side_maximum_on_the_wrong_side_of_spot_is_not_a_wall() -> None:
    """A call cluster BELOW spot is not a ceiling, and a put cluster ABOVE is not a floor."""
    profile = build_gamma_profile(
        _chain(
            [
                _quote(option_type="call", strike=40_000.0, open_interest=900.0, name="C40"),
                _quote(option_type="put", strike=90_000.0, open_interest=900.0, name="P90"),
            ]
        ),
        now=NOW,
    )
    assert profile is not None
    assert profile.call_wall is None
    assert profile.put_wall is None


# -- exclusion / "no reading" ------------------------------------------------------


def test_zero_open_interest_and_expired_instruments_never_enter_the_profile() -> None:
    profile = build_gamma_profile(
        _chain(
            [
                _quote(option_type="call", strike=SPOT, open_interest=0.0, name="C_NO_OI"),
                _quote(option_type="put", strike=SPOT, days=-1.0, open_interest=500.0, name="P_EXPIRED"),
                _quote(option_type="call", strike=SPOT, days=7.0, open_interest=7.0, name="C_LIVE"),
            ]
        ),
        now=NOW,
    )
    assert profile is not None
    assert profile.instrument_count == 1
    assert profile.expiry_count == 1


def test_a_chain_with_nothing_usable_reads_as_no_profile_not_as_zero_gamma() -> None:
    assert build_gamma_profile(_chain([]), now=NOW) is None
    assert (
        build_gamma_profile(
            _chain([_quote(option_type="call", strike=SPOT, open_interest=0.0)]), now=NOW
        )
        is None
    )
    assert (
        build_gamma_profile(
            _chain([_quote(option_type="put", strike=SPOT, days=-5.0)]), now=NOW
        )
        is None
    )


# -- fail-closed contracts ---------------------------------------------------------


@pytest.mark.parametrize(
    "override",
    [
        {"strike": 0.0},
        {"forward": 0.0},
        {"implied_vol": 0.0},
        {"implied_vol": float("nan")},
        {"open_interest": -1.0},
        {"contract_size": 0.0},
        {"option_type": "straddle"},
    ],
)
def test_option_quote_refuses_an_unusable_row(override) -> None:
    with pytest.raises(ValueError):
        _quote(option_type=override.pop("option_type", "call"), strike=override.pop("strike", SPOT), **override)


def test_option_quote_requires_timezone_aware_expiry() -> None:
    with pytest.raises(ValueError):
        OptionQuote(
            instrument_name="BTC-X",
            option_type="call",
            strike=SPOT,
            expiry=datetime(2026, 8, 1),  # naive
            open_interest=1.0,
            contract_size=1.0,
            forward_price=SPOT,
            implied_vol=0.5,
        )


def test_option_chain_refuses_a_non_positive_spot() -> None:
    with pytest.raises(ValueError):
        OptionChain(currency="BTC", spot=0.0, quotes=(), snapshot_at=NOW)


# -- freshness (24/7 venue) --------------------------------------------------------


def test_freshness_grades_fresh_degraded_dead_and_a_future_stamp() -> None:
    assert grade_chain_freshness(snapshot_at=NOW - timedelta(seconds=60), now=NOW) is (
        MacroFreshness.FRESH
    )
    assert grade_chain_freshness(snapshot_at=NOW - timedelta(minutes=30), now=NOW) is (
        MacroFreshness.DEGRADED
    )
    assert grade_chain_freshness(snapshot_at=NOW - timedelta(hours=6), now=NOW) is (
        MacroFreshness.DEAD
    )
    assert grade_chain_freshness(snapshot_at=NOW + timedelta(minutes=10), now=NOW) is (
        MacroFreshness.DEAD
    )
    assert grade_chain_freshness(snapshot_at=None, now=NOW) is MacroFreshness.DEAD


def test_session_closed_is_never_graded_for_a_247_venue() -> None:
    for age_seconds in (0, 60, 1_000, 10_000, 100_000):
        grade = grade_chain_freshness(snapshot_at=NOW - timedelta(seconds=age_seconds), now=NOW)
        assert grade is not MacroFreshness.SESSION_CLOSED


# -- cross-layer label contract ----------------------------------------------------


def test_anchor_kind_labels_are_pinned_to_the_strategy_enum() -> None:
    """``observe`` may not import ``strategy`` (arch test), so the labels are locked HERE.

    If ``AnchorKind.GEX``/``MAX_PAIN`` were ever renamed, the INN-1b weapon that lifts these
    levels into a MicroAnchor would silently stop matching — this test is that tripwire.
    """
    assert GEX_ANCHOR_KIND == AnchorKind.GEX.value
    assert MAX_PAIN_ANCHOR_KIND == AnchorKind.MAX_PAIN.value
    profile = build_gamma_profile(_chain([_quote(option_type="call", strike=SPOT)]), now=NOW)
    assert profile is not None
    assert profile.anchor_kind == AnchorKind.GEX.value


# --- forward-vs-spot basis: the move size must be measured in the forward -------------


def test_the_move_size_uses_the_forward_not_spot_so_a_basis_changes_the_answer() -> None:
    """Γ is ∂²V/∂F², so the 1% move is 1% of F. An S²-only form would ignore the basis entirely.

    Live basis measured 2026-07-26 ran +0.003% (front) to +3.865% (11-month) — tenor-dependent, so
    collapsing F into S mis-weights the long end of the very chain the flip grid is built on.
    """
    forward = SPOT * 1.04  # a long-dated Deribit forward sits materially above the index
    quote = _quote(option_type="call", strike=SPOT, days=30.0, open_interest=100.0, forward=forward)
    tenor = 30.0 * 24.0 * 3600.0 / YEAR
    gamma = black76_gamma(
        forward=forward, strike=SPOT, tenor_years=tenor, implied_vol=0.50, rate=0.0
    )
    expected = gamma * (0.01 * forward) * SPOT * 100.0 * 1.0
    wrong_spot_squared = gamma * 0.01 * SPOT * SPOT * 100.0 * 1.0

    profile = build_gamma_profile(_chain([quote]), now=NOW)
    assert profile is not None
    assert profile.gex_total == pytest.approx(expected)
    # And it must NOT equal the S²-only form (that is the defect being locked out).
    assert profile.gex_total != pytest.approx(wrong_spot_squared)
    assert profile.gex_total == pytest.approx(wrong_spot_squared * (forward / SPOT))


def test_with_no_basis_the_two_forms_coincide() -> None:
    """Sanity: the fix is a no-op exactly when F == S (the equity case the classic form assumes)."""
    quote = _quote(option_type="call", strike=SPOT, days=30.0, open_interest=100.0, forward=SPOT)
    tenor = 30.0 * 24.0 * 3600.0 / YEAR
    gamma = black76_gamma(forward=SPOT, strike=SPOT, tenor_years=tenor, implied_vol=0.50)
    profile = build_gamma_profile(_chain([quote]), now=NOW)
    assert profile is not None
    assert profile.gex_total == pytest.approx(gamma * 0.01 * SPOT * SPOT * 100.0)


def test_the_flip_grid_scales_the_forward_and_the_move_size_together() -> None:
    """A mixed scaled/unscaled price in the grid would move the crossing; re-observation locks it."""
    quotes = [
        _quote(option_type="put", strike=SPOT * 0.92, open_interest=700.0, forward=SPOT * 1.03),
        _quote(option_type="call", strike=SPOT * 1.08, open_interest=700.0, forward=SPOT * 1.03),
    ]
    profile = build_gamma_profile(_chain(quotes), now=NOW)
    assert profile is not None
    flip = profile.gamma_flip_level
    assert flip is not None
    below = build_gamma_profile(_repriced(quotes, factor=flip / SPOT * 0.97), now=NOW)
    above = build_gamma_profile(_repriced(quotes, factor=flip / SPOT * 1.03), now=NOW)
    assert below is not None and above is not None
    assert below.gex_total < 0.0 < above.gex_total


def test_the_flip_level_is_invariant_under_a_global_sign_inversion() -> None:
    """Negating a function preserves its zeros — the open crypto dealer-side question cannot move it.

    Inverting the convention globally is exactly "swap every call with every put", so this rebuilds
    the chain that way and requires the SAME crossing while ``gex_total`` negates.
    """
    quotes = [
        _quote(option_type="put", strike=SPOT * 0.90, open_interest=800.0, name="P"),
        _quote(option_type="call", strike=SPOT * 1.06, open_interest=650.0, name="C"),
    ]
    inverted = [
        OptionQuote(
            instrument_name=q.instrument_name,
            option_type=("put" if q.option_type == "call" else "call"),
            strike=q.strike,
            expiry=q.expiry,
            open_interest=q.open_interest,
            contract_size=q.contract_size,
            forward_price=q.forward_price,
            implied_vol=q.implied_vol,
            interest_rate=q.interest_rate,
        )
        for q in quotes
    ]
    base = build_gamma_profile(_chain(quotes), now=NOW)
    flipped = build_gamma_profile(_chain(inverted), now=NOW)
    assert base is not None and flipped is not None
    assert base.gex_total == pytest.approx(-flipped.gex_total)
    assert base.gamma_notional_total == pytest.approx(flipped.gamma_notional_total)
    assert base.gamma_flip_level is not None and flipped.gamma_flip_level is not None
    assert base.gamma_flip_level == pytest.approx(flipped.gamma_flip_level)


def test_max_pain_weights_by_contract_size_not_raw_open_interest() -> None:
    """Latent guard: with a mixed-size chain a raw OI sum would rank 0.1-coin == 1-coin contracts."""
    quotes = [
        # 10 contracts of 1.0 coin on one side vs 10 contracts of 0.1 coin on the other: the
        # size-weighted pin must sit where the LARGER notional is protected.
        _quote(option_type="put", strike=70_000.0, days=1.0, open_interest=10.0,
               contract_size=1.0, name="P70_BIG"),
        _quote(option_type="call", strike=50_000.0, days=1.0, open_interest=10.0,
               contract_size=0.1, name="C50_SMALL"),
    ]
    profile = build_gamma_profile(_chain(quotes), now=NOW, wall_count=3)
    assert profile is not None
    # pain(50k) = put 10*1.0*20000 = 200_000 ; pain(70k) = call 10*0.1*20000 = 20_000 -> 70k wins.
    assert profile.max_pain == pytest.approx(70_000.0)
    # The noise gauge stays a RAW contract count, matching its name.
    assert profile.max_pain_open_interest == pytest.approx(20.0)
