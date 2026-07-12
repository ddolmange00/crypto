"""P1 market_context contract and legacy import parity.

W5-S8(2026-07-12): engine/decide 소멸 — signal 층 re-export wrapper 3종
(tier_classifier·tiered_micro_scorer·sector_map) 삭제, parity → 소멸-pin 전환.
seq_thresholds 는 engine/decide/grade → trade/entry 로 물리 이주(AST-identical).
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

# 구경로 문자열은 조합으로만 구성(W5-S8 구경로 grep-0 게이트 — 실코드 참조 아님).
_LEGACY_SIGNAL_PKG = ".".join(("engine", "decide", "signal"))


def test_market_context_exports_tier_micro_and_sector_contracts():
    tier = importlib.import_module("trade.observe.market_context.tier")
    micro_score = importlib.import_module("trade.observe.market_context.micro_score")
    sector = importlib.import_module("trade.observe.market_context.sector")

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


def test_legacy_signal_wrappers_are_gone():
    """W5-S8 소멸-pin: signal 층 market_context re-export wrapper 는 import 불가."""
    for legacy_module in (
        f"{_LEGACY_SIGNAL_PKG}.tier_classifier",
        f"{_LEGACY_SIGNAL_PKG}.tiered_micro_scorer",
        f"{_LEGACY_SIGNAL_PKG}.alt_specific.sector_map",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(legacy_module)


def test_analysis_no_longer_imports_market_context_from_signal():
    root = Path(__file__).resolve().parents[1]
    confluence = (root / "trade" / "observe" / "analysis" / "confluence.py").read_text()
    relative_strength = (root / "trade" / "observe" / "analysis" / "relative_strength.py").read_text()
    entry_quality = (root / "trade" / "entry" / "entry_quality_score.py").read_text()

    assert f"{_LEGACY_SIGNAL_PKG}.tier_classifier" not in confluence
    assert f"{_LEGACY_SIGNAL_PKG}.tiered_micro_scorer" not in confluence
    assert f"{_LEGACY_SIGNAL_PKG}.alt_specific.sector_map" not in relative_strength
    assert f"{_LEGACY_SIGNAL_PKG}.seq_quality" not in entry_quality
    assert "trade.observe.market_context.tier" in confluence
    assert "trade.observe.market_context.micro_score" in confluence
    assert "trade.observe.market_context.sector" in relative_strength
    # W5-S8: SEQ RR 상수 정본 = trade/entry/seq_thresholds.py (구 engine/decide/grade 소멸).
    assert "trade.entry.seq_thresholds" in entry_quality
