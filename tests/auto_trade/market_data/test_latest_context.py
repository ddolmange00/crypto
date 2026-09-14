"""B4 latest-context holder (observe/latest_context.py) — PIT + staleness read gates."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.market_data.latest_context import LatestMarketContextHolder
from auto_trade.market_data.macro_calendar import resolve_event_context
from auto_trade.market_data.market_context import MarketContext, UsMarketContext
from auto_trade.market_data.us_session import UsSessionState

NOW = datetime(2026, 7, 22, 15, 0, tzinfo=timezone.utc)


def _context(resolved_at: datetime) -> MarketContext:
    us = UsMarketContext(resolved_at=resolved_at, session_state=UsSessionState.REGULAR, fields={})
    return MarketContext(
        resolved_at=resolved_at, us_market=us, events=resolve_event_context(resolved_at)
    )


def test_absent_publish_returns_none() -> None:
    holder = LatestMarketContextHolder()
    assert holder.latest_within(NOW, 600.0) is None


def test_fresh_context_is_returned() -> None:
    holder = LatestMarketContextHolder()
    ctx = _context(NOW - timedelta(seconds=30))
    holder.publish(ctx)
    assert holder.latest_within(NOW, 600.0) is ctx


def test_future_dated_context_is_refused_lookahead_guard() -> None:
    holder = LatestMarketContextHolder()
    holder.publish(_context(NOW + timedelta(seconds=5)))  # resolved AFTER the decision now.
    assert holder.latest_within(NOW, 600.0) is None


def test_stale_context_is_refused() -> None:
    holder = LatestMarketContextHolder()
    holder.publish(_context(NOW - timedelta(seconds=1200)))  # older than max_age.
    assert holder.latest_within(NOW, 600.0) is None


def test_publish_rejects_non_context() -> None:
    with pytest.raises(ValueError):
        LatestMarketContextHolder().publish(object())


def test_latest_within_requires_positive_max_age() -> None:
    with pytest.raises(ValueError):
        LatestMarketContextHolder().latest_within(NOW, 0.0)
