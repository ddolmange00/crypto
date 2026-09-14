"""MarketContext data structures (O6 Stage 1)."""

from __future__ import annotations

from datetime import datetime, timezone

from auto_trade.market_data.market_context import MacroField, UsMarketContext
from auto_trade.market_data.us_session import MacroFreshness, UsSessionState


def _field(name, freshness) -> MacroField:
    return MacroField(name=name, kind="etf", value=1.0, event_time=None, freshness=freshness)


def test_macro_field_health() -> None:
    assert _field("SPY", MacroFreshness.FRESH).is_healthy
    assert _field("SPY", MacroFreshness.SESSION_CLOSED).is_healthy
    assert not _field("SPY", MacroFreshness.DEGRADED).is_healthy
    assert not _field("SPY", MacroFreshness.DEAD).is_healthy
    assert _field("SPY", MacroFreshness.DEAD).is_dead


def test_us_market_context_dead_fields() -> None:
    now = datetime(2026, 7, 22, 15, 0, tzinfo=timezone.utc)
    fields = {
        "SPY": _field("SPY", MacroFreshness.FRESH),
        "QQQ": _field("QQQ", MacroFreshness.DEAD),
        "TLT": _field("TLT", MacroFreshness.DEAD),
    }
    ctx = UsMarketContext(resolved_at=now, session_state=UsSessionState.REGULAR, fields=fields)
    assert ctx.dead_fields == ("QQQ", "TLT")
    assert ctx.any_dead is True
    assert ctx.field("SPY").name == "SPY"
    assert ctx.field("NONE") is None
