"""Pure-math tests for :mod:`crypto_etl.options_gamma` (PLAN I38-e C90-22). No network; synthetic chains only."""

from __future__ import annotations

import math

from crypto_etl.options_gamma import CALL, PUT, OptionQuote, build_gamma_profile


def _quote(option_type, strike, oi, *, tenor=0.1, spot=100.0, vol=0.6, contract_size=1.0):
    return OptionQuote(
        instrument_name=f"TEST-{strike}-{option_type}",
        option_type=option_type,
        strike=strike,
        tenor_years=tenor,
        open_interest=oi,
        contract_size=contract_size,
        forward_price=spot,
        implied_vol=vol,
    )


def test_empty_chain_gives_no_profile():
    assert build_gamma_profile("BTC", 100.0, []) is None
    assert build_gamma_profile("BTC", 100.0, [_quote(CALL, 100.0, 0.0)]) is None  # zero OI is unusable


def test_sign_convention_calls_positive_puts_negative():
    call_only = build_gamma_profile("BTC", 100.0, [_quote(CALL, 100.0, 10.0)])
    put_only = build_gamma_profile("BTC", 100.0, [_quote(PUT, 100.0, 10.0)])
    assert call_only is not None and put_only is not None
    assert call_only.gex_total > 0
    assert put_only.gex_total < 0
    # Same strike/OI/vol/tenor -> identical Black-76 gamma magnitude, opposite sign.
    assert math.isclose(call_only.gex_total, -put_only.gex_total, rel_tol=1e-9)
    assert math.isclose(call_only.gamma_notional_total, put_only.gamma_notional_total, rel_tol=1e-9)


def test_gamma_flip_level_is_between_dominant_put_and_call_strikes():
    quotes = [_quote(PUT, 90.0, 50.0), _quote(CALL, 110.0, 50.0)]
    profile = build_gamma_profile("BTC", 100.0, quotes)
    assert profile is not None
    # Below spot, put gamma dominates as spot nears 90 (gex more negative); above spot, call gamma
    # dominates as spot nears 110 (gex more positive) -> a crossing must exist strictly between them.
    assert profile.gamma_flip_level is not None
    assert 90.0 < profile.gamma_flip_level < 110.0


def test_max_pain_is_nearest_expiry_only_and_matches_hand_calculation():
    # Nearest expiry (tenor 0.05), hand-computed pain(K) = sum(OI * intrinsic):
    #   pain(90)=150, pain(100)=100, pain(110)=150 -> unique minimum at strike 100.
    near = [
        _quote(CALL, 90.0, 5.0, tenor=0.05), _quote(CALL, 100.0, 5.0, tenor=0.05),
        _quote(PUT, 100.0, 5.0, tenor=0.05), _quote(PUT, 110.0, 5.0, tenor=0.05),
    ]
    far = [_quote(CALL, 200.0, 1000.0, tenor=1.0)]  # would dominate an all-expiry aggregate; must be ignored
    profile = build_gamma_profile("BTC", 100.0, near + far)
    assert profile is not None
    assert profile.max_pain == 100.0
    assert math.isclose(profile.max_pain_expiry_tenor_years, 0.05)


def test_walls_pick_the_highest_oi_strike_on_the_correct_side_of_spot():
    quotes = [
        _quote(CALL, 110.0, 5.0), _quote(CALL, 120.0, 50.0),  # call wall should be 120 (higher OI)
        _quote(PUT, 90.0, 5.0), _quote(PUT, 80.0, 40.0),      # put wall should be 80 (higher OI)
        _quote(CALL, 95.0, 1000.0),  # below spot: not a call wall candidate even with huge OI
    ]
    profile = build_gamma_profile("BTC", 100.0, quotes)
    assert profile is not None
    assert profile.call_wall == 120.0
    assert profile.put_wall == 80.0


def test_gamma_flip_level_is_invariant_under_a_global_sign_inversion():
    quotes = [_quote(PUT, 90.0, 50.0), _quote(CALL, 110.0, 50.0)]
    profile = build_gamma_profile("BTC", 100.0, quotes)
    flipped = [_quote(CALL if q.option_type == PUT else PUT, q.strike, q.open_interest) for q in quotes]
    inverted_profile = build_gamma_profile("BTC", 100.0, flipped)
    assert profile is not None and inverted_profile is not None
    assert math.isclose(profile.gamma_flip_level, inverted_profile.gamma_flip_level, rel_tol=1e-9)
    assert math.isclose(profile.gex_total, -inverted_profile.gex_total, rel_tol=1e-9)
