"""P1 market_context contract and legacy import parity."""

from __future__ import annotations

import importlib
from pathlib import Path


def test_market_context_exports_tier_micro_and_sector_contracts():
    tier = importlib.import_module("engine.observe.market_context.tier")
    micro_score = importlib.import_module("engine.observe.market_context.micro_score")
    sector = importlib.import_module("engine.observe.market_context.sector")

    assert tier.classify_symbol_tier("BTCUSDT") == tier.TIER_BTC
    assert tier.classify_symbol_tier("ETHUSDT") == tier.TIER_MAJOR_ALT
    assert tier.classify_symbol_tier("DOGEUSDT") == tier.TIER_SMALL_ALT
    assert sector.get_sector("ETHUSDT") == "layer1"

    delta, reason, side = micro_score.score_micro_by_tier(
        {
            "net_side": "long",
            "net_strength": 1.0,
            "obi": {"signal_side": "long", "strength": 1.0},
            "tfi": {"signal_side": "long", "strength": 1.0},
        },
        tier.TIER_BTC,
    )
    assert (delta, side) == (10, "long")
    assert "micro[btc]" in reason


def test_legacy_signal_imports_reexport_market_context_objects():
    market_tier = importlib.import_module("engine.observe.market_context.tier")
    market_micro = importlib.import_module("engine.observe.market_context.micro_score")
    market_sector = importlib.import_module("engine.observe.market_context.sector")

    legacy_tier = importlib.import_module("engine.decide.signal.tier_classifier")
    legacy_micro = importlib.import_module("engine.decide.signal.tiered_micro_scorer")
    legacy_sector = importlib.import_module("engine.decide.signal.alt_specific.sector_map")

    assert legacy_tier.classify_symbol_tier is market_tier.classify_symbol_tier
    assert legacy_tier.TIER_BTC == market_tier.TIER_BTC
    assert legacy_micro.score_micro_by_tier is market_micro.score_micro_by_tier
    assert legacy_micro.check_micro_hard_block is market_micro.check_micro_hard_block
    assert legacy_sector.get_sector is market_sector.get_sector


def test_analysis_no_longer_imports_market_context_from_signal():
    root = Path(__file__).resolve().parents[1]
    confluence = (root / "engine" / "observe" / "analysis" / "confluence.py").read_text()
    relative_strength = (root / "engine" / "observe" / "analysis" / "relative_strength.py").read_text()
    entry_quality = (root / "engine" / "observe" / "analysis" / "entry_quality_score.py").read_text()

    assert "engine.decide.signal.tier_classifier" not in confluence
    assert "engine.decide.signal.tiered_micro_scorer" not in confluence
    assert "engine.decide.signal.alt_specific.sector_map" not in relative_strength
    assert "engine.decide.signal.seq_quality" not in entry_quality
    assert "engine.observe.market_context.tier" in confluence
    assert "engine.observe.market_context.micro_score" in confluence
    assert "engine.observe.market_context.sector" in relative_strength
    assert "engine.decide.grade.seq_thresholds" in entry_quality
