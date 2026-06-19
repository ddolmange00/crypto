"""Tier policy resolver tests."""
from __future__ import annotations

from engine.infra.policy.tier_policy_resolver import resolve_tier_policy


def test_btc_policy_allows_growth_actions():
    p = resolve_tier_policy("BTCUSDT", "scalp", "neutral")
    assert p.tier == "btc"
    assert p.allows_action("ADD_PARTIAL")
    assert p.allows_action("HEDGE_SMALL")
    assert p.max_pyramid_legs >= 1


def test_major_policy_allows_add_but_blocks_hedge():
    p = resolve_tier_policy("ETHUSDT", "scalp", "neutral")
    assert p.tier == "major_alt"
    assert p.allows_action("ADD_PARTIAL")
    assert not p.allows_action("HEDGE_SMALL")
    assert p.min_confidence_for_action("ADD_PARTIAL") > resolve_tier_policy(
        "BTCUSDT", "scalp", "neutral"
    ).min_confidence_for_action("ADD_PARTIAL")


def test_small_alt_policy_blocks_growth_and_enables_shadow():
    p = resolve_tier_policy("DOGEUSDT", "scalp", "neutral")
    assert p.tier == "small_alt"
    assert not p.allows_action("ADD_PARTIAL")
    assert not p.allows_action("EXTEND_HORIZON")
    assert p.allows_action("FULL_EXIT")
    assert p.shadow_blocked_opportunities is True


def test_entry_min_uses_threshold_matrix():
    btc = resolve_tier_policy("BTCUSDT", "scalp", "neutral")
    small = resolve_tier_policy("DOGEUSDT", "scalp", "neutral")
    assert btc.entry_score_min == 50
    assert small.entry_score_min == 58


def test_env_can_override_small_entry_threshold(monkeypatch):
    monkeypatch.setenv("CRYPTO_POLICY_ENTRY_MIN_SMALL", "72")
    p = resolve_tier_policy("DOGEUSDT", "scalp", "neutral")
    assert p.entry_score_min == 72


def test_addon_ratio_clamp():
    p = resolve_tier_policy("BTCUSDT", "scalp", "neutral")
    ratio, reason = p.clamp_addon_ratio(p.max_addon_qty_ratio + 0.5)
    assert ratio == p.max_addon_qty_ratio
    assert reason and "addon_qty_ratio_capped" in reason


def test_growth_action_confidence_floor_blocks_low_confidence():
    p = resolve_tier_policy("ETHUSDT", "scalp", "neutral")
    reason = p.confidence_block_reason("ADD_PARTIAL", 0.70)
    assert reason == "tier_policy:major_alt:confidence_below_floor:ADD_PARTIAL:0.70<0.75"
    assert p.confidence_block_reason("ADD_PARTIAL", 0.75) == ""


def test_defensive_actions_have_no_confidence_floor():
    p = resolve_tier_policy("DOGEUSDT", "scalp", "neutral")
    assert p.min_confidence_for_action("TIGHTEN_SL") == 0.0
    assert p.confidence_block_reason("TIGHTEN_SL", 0.0) == ""


def test_env_can_override_action_confidence_floor(monkeypatch):
    monkeypatch.setenv("CRYPTO_POLICY_ACTION_CONF_ADD_PARTIAL_MAJOR", "0.82")
    p = resolve_tier_policy("ETHUSDT", "scalp", "neutral")
    assert p.min_confidence_for_action("ADD_PARTIAL") == 0.82
