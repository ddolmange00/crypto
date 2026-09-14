"""N5 raw cross-asset fact: PIT provenance without a hard-coded trading direction."""

from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.macro_alignment import (
    MACRO_ALIGNMENT_UNIVERSE,
    REASON_NO_HEALTHY_FIELDS,
    REASON_OBSERVED,
    MacroAlignmentFact,
    abstain,
    from_market_context,
)
from auto_trade.market_data.macro_calendar import resolve_event_context
from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState

NOW = datetime(2026, 8, 18, 14, 0, tzinfo=timezone.utc)


def _context(*, reversed_order: bool = False) -> MarketContext:
    rows = [
        (
            "SPY",
            MacroField(
                name="SPY",
                kind="etf",
                value=650.0,
                change_pct=0.42,
                prev_close=647.28,
                event_time=NOW - timedelta(seconds=30),
                freshness=MacroFreshness.FRESH,
            ),
        ),
        (
            "^VIX",
            MacroField(
                name="^VIX",
                kind="index",
                value=15.2,
                change_pct=-1.1,
                prev_close=15.37,
                event_time=NOW - timedelta(seconds=20),
                freshness=MacroFreshness.FRESH,
            ),
        ),
        (
            "QQQ",
            MacroField(
                name="QQQ",
                kind="etf",
                value=None,
                event_time=None,
                freshness=MacroFreshness.DEAD,
            ),
        ),
    ]
    if reversed_order:
        rows.reverse()
    us_market = UsMarketContext(
        resolved_at=NOW,
        session_state=UsSessionState.REGULAR,
        fields=dict(rows),
    )
    return MarketContext(
        resolved_at=NOW,
        us_market=us_market,
        events=resolve_event_context(NOW),
    )


def test_projection_preserves_raw_components_pit_and_coverage() -> None:
    fact = from_market_context(_context())

    assert fact.usable and fact.reason == REASON_OBSERVED
    assert fact.resolved_at == NOW
    assert fact.session_state is UsSessionState.REGULAR
    assert fact.coverage == pytest.approx(2 / len(MACRO_ALIGNMENT_UNIVERSE))
    assert fact.healthy_fields == ("SPY", "^VIX")
    assert fact.components["SPY"].change_pct == pytest.approx(0.42)
    assert fact.components["SPY"].event_time == NOW - timedelta(seconds=30)
    assert fact.components["QQQ"].freshness is MacroFreshness.DEAD

    # This is an observation fact, not a fixed-sign risk-on/off verdict.
    names = {item.name for item in fields(MacroAlignmentFact)}
    assert "side" not in names
    assert "risk_score" not in names
    assert "alignment_score" not in names


def test_revision_is_content_stable_not_mapping_order_dependent() -> None:
    first = from_market_context(_context())
    second = from_market_context(_context(reversed_order=True))

    assert first.revision == second.revision
    assert len(first.revision) == 16


def test_no_healthy_fields_is_a_reasoned_abstain() -> None:
    context = _context()
    dead = {
        name: MacroField(
            name=name,
            kind=field.kind,
            value=None,
            event_time=None,
            freshness=MacroFreshness.DEAD,
        )
        for name, field in context.us_market.fields.items()
    }
    fact = from_market_context(
        MarketContext(
            resolved_at=NOW,
            us_market=UsMarketContext(
                resolved_at=NOW,
                session_state=UsSessionState.REGULAR,
                fields=dead,
            ),
            events=context.events,
        )
    )

    assert not fact.usable
    assert fact.reason == REASON_NO_HEALTHY_FIELDS
    assert fact.coverage == 0.0


def test_fact_mapping_is_immutable_and_blind_fact_keeps_cause() -> None:
    fact = from_market_context(_context())
    with pytest.raises(TypeError):
        fact.components["SPY"] = fact.components["SPY"]  # type: ignore[index]

    blind = abstain("collector_unwired")
    assert not blind.usable and blind.reason == "collector_unwired"
    assert blind.resolved_at is None and blind.components == {}
