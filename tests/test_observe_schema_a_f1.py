"""A-F1 — 관찰 decision 스키마 · focus 심볼 pin."""
from __future__ import annotations

from trade.strategy.scenario.observe_schema import (
    DECISION_SCHEMA_KEYS,
    DEFAULT_FOCUS_SYMBOLS,
    OBSERVE_DECISION_SCHEMA_VERSION,
    build_decision_schema_fields,
    confirm_result_from_state,
    empty_decision_schema,
    planned_rr_from_coords,
    resolve_focus_symbols,
)


def test_schema_version_and_keys():
    assert OBSERVE_DECISION_SCHEMA_VERSION.startswith("observe_decision.")
    empty = empty_decision_schema()
    for k in DECISION_SCHEMA_KEYS:
        assert k in empty


def test_planned_rr():
    assert planned_rr_from_coords(100, 97, 110, "long") == round(10 / 3, 4)
    assert planned_rr_from_coords(100, 103, 90, "short") == round(10 / 3, 4)
    assert planned_rr_from_coords(None, 97, 110) is None


def test_confirm_result_labels():
    assert confirm_result_from_state("WATCH") == "pending"
    assert confirm_result_from_state("APPROACH_CONFIRM") == "pending"
    assert confirm_result_from_state("ENTER_1") == "confirmed"
    assert confirm_result_from_state("ABORT") == "aborted"
    assert confirm_result_from_state("") == "n/a"


def test_build_decision_fields():
    d = build_decision_schema_fields({
        "side": "long", "enter1": 100.0, "structural_sl": 97.0, "tp": 110.0,
        "trade_style": "swing", "scenario_type": "breakout_retest_long",
        "queue_state": "APPROACH_CONFIRM", "confirm_mode": "retest_reclaim",
        "leg_policy": "single", "strategy_id": "B_breakout_day",
    })
    assert d["schema_version"] == OBSERVE_DECISION_SCHEMA_VERSION
    assert d["planned_rr"] is not None and d["planned_rr"] > 0
    assert d["confirm_result"] == "pending"
    assert d["confirm_mode"] == "retest_reclaim"
    assert d["trade_style"] == "swing"
    assert d["archetype"]  # non-empty for breakout type


def test_focus_default_six():
    f = resolve_focus_symbols(None)
    assert "BTCUSDT" in f
    assert len(f) >= 4
    # explicit override
    assert resolve_focus_symbols(["btcusdt", "ethusdt"]) == ("BTCUSDT", "ETHUSDT")
    # module default constant
    assert len(DEFAULT_FOCUS_SYMBOLS) == 6
    assert DEFAULT_FOCUS_SYMBOLS[0] == "BTCUSDT"
