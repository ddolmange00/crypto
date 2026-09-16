"""Profiles order costs; attribution keeps gross identical across profiles."""
import pytest

from research.lab.r3_execution.attribution import build_attribution, calculate_gross_quote
from research.lab.r3_execution.execution_profiles import (
    build_base_profile,
    build_optimistic_profile,
    build_profile,
    build_stressed_profile,
)

CASE = dict(
    side="LONG",
    entry_mid=100.0,
    exit_mid=101.0,
    quantity=2.0,
    reference_depth_qty=100.0,
    settlements=1,
)


def test_profile_names_resolve():
    assert build_profile("optimistic").name == "optimistic"
    assert build_profile("base").name == "base"
    assert build_profile("stressed").name == "stressed"
    with pytest.raises(ValueError):
        build_profile("ultra")


def test_optimistic_fees_below_base_below_stressed():
    opt = build_optimistic_profile()
    base = build_base_profile()
    stressed = build_stressed_profile()
    assert opt.taker_fee_bps < base.taker_fee_bps < stressed.taker_fee_bps
    assert opt.maker_fee_bps < base.maker_fee_bps < stressed.maker_fee_bps


def test_gross_identical_across_profiles_net_ordered():
    nets = {}
    grosses = set()
    for profile in (
        build_optimistic_profile(),
        build_base_profile(),
        build_stressed_profile(),
    ):
        attr = build_attribution(role="taker", profile=profile, **CASE)
        grosses.add(attr.gross_quote)
        nets[profile.name] = attr.net_quote
        assert attr.drag.total_quote >= 0  # taker LONG drag is non-negative
        assert attr.net_quote == pytest.approx(attr.gross_quote - attr.drag.total_quote)
        assert attr.net_quote <= attr.gross_quote
    assert len(grosses) == 1  # alpha untouched by execution profile
    assert nets["optimistic"] > nets["base"] > nets["stressed"]


def test_gross_direction():
    assert calculate_gross_quote(
        side="LONG", entry_mid=100.0, exit_mid=101.0, quantity=2.0
    ) == pytest.approx(2.0)
    assert calculate_gross_quote(
        side="SHORT", entry_mid=100.0, exit_mid=101.0, quantity=2.0
    ) == pytest.approx(-2.0)


def test_maker_net_beats_taker_net_same_profile():
    profile = build_base_profile()
    maker = build_attribution(role="maker", profile=profile, **CASE)
    taker = build_attribution(role="taker", profile=profile, **CASE)
    assert maker.gross_quote == taker.gross_quote
    assert maker.net_quote > taker.net_quote
