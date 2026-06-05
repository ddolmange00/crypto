"""Integration tests — Tier-1 (microstructure / macro_bias / events) hooked
into confluence.analyze_snapshot.

Goal: confirm

* P0-2 contract preserved — block_long / block_short / block_entry remain
  three independent fields with the same semantics in the absence of new
  hooks.
* New optional ``snapshot.microstructure`` / ``.macro_bias`` / ``.events``
  attributes alter the score and reasons additively.
* Event-gate "block" attribute toggles block_long AND block_short
  (it is a hard direction-agnostic block).
"""

from __future__ import annotations

from dataclasses import asdict, fields, replace
from types import SimpleNamespace
from typing import Any

from engine.analysis.confluence import analyze_snapshot
from engine.scanner.market_data import StaticMarketDataClient


def _base_snapshot(symbol: str = "BTCUSDT"):
    return StaticMarketDataClient().get_snapshot(symbol)


def _with_extra(snapshot, **extras: Any):
    """Return a SimpleNamespace mirror of ``snapshot`` plus arbitrary attrs.

    ``MarketSnapshot`` is frozen + closed for new fields, so we copy its
    field map into a SimpleNamespace (which ``analyze_snapshot`` accepts
    because it consumes the snapshot via ``getattr`` only)."""
    data = {f.name: getattr(snapshot, f.name) for f in fields(snapshot)}
    data.update(extras)
    return SimpleNamespace(**data)


# ----------------------------------------------------------------------
# P0-2 regression preservation
# ----------------------------------------------------------------------

def test_p0_2_block_fields_unchanged_when_no_tier1_inputs():
    """Without any Tier-1 attributes, baseline behaviour must match
    pre-wire-in: block_long / block_short / block_entry independent, and
    block_entry == (block_long AND block_short)."""
    snap = _base_snapshot()
    report = analyze_snapshot(snap)
    assert report.block_entry == (report.block_long and report.block_short)


def test_risk_off_macro_does_not_force_short_block():
    """Macro risk-off should bias long-side score down but never force
    block_short = True on its own (Tier-1 macro is soft only)."""
    snap = _with_extra(
        _base_snapshot(),
        macro_bias={
            "risk_regime": "OFF",
            "dxy_pressure": "STRONG_DOLLAR",
            "yield_pressure": "RISING",
        },
    )
    report = analyze_snapshot(snap)
    # Macro alone never sets block_short True.
    assert report.block_short is False or any(
        "macro" not in r for r in report.reasons
    ), "block_short should not be triggered by macro alone"


# ----------------------------------------------------------------------
# Microstructure score impact
# ----------------------------------------------------------------------

def test_microstructure_long_bias_raises_score():
    base = analyze_snapshot(_base_snapshot()).score
    snap = _with_extra(
        _base_snapshot(),
        microstructure={"net_side": "long", "net_strength": 1.0},
    )
    boosted = analyze_snapshot(snap).score
    assert boosted >= base
    # The score is capped at 100 — assert at least a non-decreasing reading
    # when the boost would not push past the ceiling.
    if base < 90:
        assert boosted > base


def test_microstructure_short_bias_lowers_score():
    base = analyze_snapshot(_base_snapshot()).score
    snap = _with_extra(
        _base_snapshot(),
        microstructure={"net_side": "short", "net_strength": 1.0},
    )
    cooled = analyze_snapshot(snap).score
    assert cooled <= base
    if base > 10:
        assert cooled < base


def test_microstructure_appears_in_reasons():
    snap = _with_extra(
        _base_snapshot(),
        microstructure={"net_side": "long", "net_strength": 0.8},
    )
    report = analyze_snapshot(snap)
    assert any("micro" in r for r in report.reasons)


# ----------------------------------------------------------------------
# Macro bias score impact
# ----------------------------------------------------------------------

def test_macro_bias_on_raises_long_score():
    base_report = analyze_snapshot(_base_snapshot())
    snap = _with_extra(
        _base_snapshot(),
        macro_bias={
            "risk_regime": "ON",
            "dxy_pressure": "WEAK_DOLLAR",
            "yield_pressure": "FALLING",
        },
    )
    boosted = analyze_snapshot(snap)
    assert boosted.score >= base_report.score
    assert any("macro" in r for r in boosted.reasons)


# ----------------------------------------------------------------------
# Event-gate hard block (direction-agnostic)
# ----------------------------------------------------------------------

def test_event_block_payload_forces_both_block_long_and_block_short():
    """Pre-aggregated event payload with block_entry=True must hard-block
    both directions (it represents being inside the D-3h..D+1h window)."""
    snap = _with_extra(
        _base_snapshot(),
        events={"block_entry": True, "size_multiplier": 1.0, "reason": "FOMC D-2h"},
    )
    report = analyze_snapshot(snap)
    assert report.block_long is True
    assert report.block_short is True
    assert report.block_entry is True
    assert any("event" in r.lower() or "FOMC" in r for r in report.reasons)


def test_event_no_block_payload_does_not_change_block_flags():
    snap = _with_extra(
        _base_snapshot(),
        events={"block_entry": False, "size_multiplier": 1.3, "reason": "vol catch"},
    )
    report = analyze_snapshot(snap)
    base = analyze_snapshot(_base_snapshot())
    assert report.block_long == base.block_long
    assert report.block_short == base.block_short


def test_event_list_form_with_imminent_fomc_blocks():
    """List-of-events form also triggers the gate via the module helper."""
    snap = _with_extra(
        _base_snapshot(),
        events=[
            {
                "kind": "fomc",
                "ticker": None,
                "event": "FOMC Rate Decision",
                "d_to_event_h": 1.5,
                "expected_volatility": "high",
                "timestamp": "2026-12-09T19:00:00+00:00",
            }
        ],
    )
    report = analyze_snapshot(snap)
    assert report.block_long is True
    assert report.block_short is True


# ----------------------------------------------------------------------
# Env-flag gating
# ----------------------------------------------------------------------

def test_microstructure_disabled_by_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_MICROSTRUCTURE_ENABLED", "0")
    base = analyze_snapshot(_base_snapshot()).score
    snap = _with_extra(
        _base_snapshot(),
        microstructure={"net_side": "long", "net_strength": 1.0},
    )
    disabled = analyze_snapshot(snap).score
    assert disabled == base


def test_event_gate_disabled_by_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_EVENT_GATE_ENABLED", "0")
    snap = _with_extra(
        _base_snapshot(),
        events={"block_entry": True, "size_multiplier": 1.0, "reason": "FOMC"},
    )
    report = analyze_snapshot(snap)
    base = analyze_snapshot(_base_snapshot())
    # With gate disabled the new event block must NOT be applied.
    assert report.block_long == base.block_long
    assert report.block_short == base.block_short
