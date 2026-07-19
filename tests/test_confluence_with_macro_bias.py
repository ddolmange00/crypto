"""Integration tests — Tier-1 (microstructure / events) hooked into
confluence.analyze_snapshot.

Goal: confirm

* P0-2 contract preserved — block_long / block_short / block_entry remain
  three independent fields with the same semantics in the absence of new
  hooks.
* New optional ``snapshot.microstructure`` / ``.events`` attributes alter the
  score and reasons additively.
* Event-gate "block" attribute toggles block_long AND block_short
  (it is a hard direction-agnostic block).

⚠️ macro_bias tier1 훅은 [방향 재설계 2026-06-15, 도리#1]로 폐기 — macro 소프트프라이어는
evaluate_market_bias()→confluence.score 가중이 담당(별도). 관련 테스트 제거됨.
"""

from __future__ import annotations

from dataclasses import asdict, fields, replace
from types import SimpleNamespace
from typing import Any

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.scanner.market_data import StaticMarketDataClient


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


def test_event_list_form_with_imminent_fomc_downsizes_not_blocks():
    """List-of-events form: an imminent FOMC no longer *hard-blocks*.

    대표님 2026-07-15 — FOMC/CPI/NFP 하드 진입 차단은 폐기되고 size-reduce 로
    대체됐다 (``event_calendar._HARD_BLOCK_KINDS`` 비어 있음;
    ``entry_size_multiplier`` 가 발표 창에서 축소 배수를 돌려줌). 따라서 list
    형태의 imminent FOMC 는 block_long/block_short 를 baseline 대비 바꾸지 않고,
    size-down 이 reasons 로만 표면화된다. (dict-form 사전집계 payload 의
    ``block_entry=True`` 하드블록 계약은 위 테스트에서 그대로 유지된다.)"""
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
    base = analyze_snapshot(_base_snapshot())
    # 하드 진입 차단 폐기 — block 플래그는 baseline 과 동일해야 한다.
    assert report.block_long == base.block_long
    assert report.block_short == base.block_short
    # 발표 창 size-down 은 reasons 로 표면화된다.
    assert any("size-down" in r.lower() for r in report.reasons)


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
