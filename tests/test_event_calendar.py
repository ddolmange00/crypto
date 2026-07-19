"""Unit tests for trade.observe.event_calendar."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import pytest

from trade.observe.event_calendar import (
    EventCalendar,
    entry_size_multiplier,
    should_block_entry,
    upcoming_events,
)


# ----------------------------------------------------------------------
# Policy helpers (no network — events synthesised)
# ----------------------------------------------------------------------

def _ev(kind: str, delta_h: float, *, ticker=None, vol="high") -> Dict[str, Any]:
    return {
        "kind": kind,
        "ticker": ticker,
        "event": kind.upper(),
        "d_to_event_h": float(delta_h),
        "expected_volatility": vol,
        "timestamp": (datetime.now(timezone.utc) + timedelta(hours=delta_h)).isoformat(),
    }


def test_fomc_does_not_hard_block_entry():
    """대표님 2026-07-15: FOMC 도 차단 금지 · size reduce 만."""
    events = [_ev("fomc", delta_h=2.0)]  # D-2h within D-3h
    block, ev = should_block_entry(events=events)
    assert block is False
    assert ev is None
    mult, mev = entry_size_multiplier(events=events)
    assert mult < 1.0
    assert mev is not None and mev["kind"] == "fomc"


def test_cpi_does_not_hard_block_entry():
    """대표님 2026-07-15: CPI/NFP 는 차단 금지 · size reduce 만."""
    events = [_ev("cpi", delta_h=-0.5)]  # 30 min after release, inside D+1h
    block, _ = should_block_entry(events=events)
    assert block is False


def test_no_block_outside_buffer_window():
    events = [_ev("fomc", delta_h=8.0)]  # 8h ahead, outside D-3h
    block, ev = should_block_entry(events=events)
    assert block is False
    assert ev is None


def test_no_block_for_medium_volatility_event():
    events = [_ev("earnings", delta_h=1.0, ticker="COIN", vol="medium")]
    block, _ = should_block_entry(events=events)
    assert block is False


def test_size_multiplier_in_post_vol_catch_window():
    # Released 3h ago — inside D+1h..D+7h vol catch window (post=1, window=6)
    events = [_ev("fomc", delta_h=-3.0)]
    mult, ev = entry_size_multiplier(events=events)
    assert mult > 1.0
    assert ev is not None and ev["kind"] == "fomc"


def test_size_multiplier_default_outside_catch_window():
    # Released 10h ago — outside D+1h..D+7h
    events = [_ev("fomc", delta_h=-10.0)]
    mult, ev = entry_size_multiplier(events=events)
    assert mult == 1.0
    assert ev is None


def test_cpi_window_size_reduce():
    # Inside CPI window → reduce size (default 0.5), not hard block / not vol-catch boost
    events = [_ev("cpi", delta_h=-0.5)]
    mult, ev = entry_size_multiplier(events=events)
    assert mult < 1.0
    assert ev is not None and ev["kind"] == "cpi"


def test_size_multiplier_only_for_high_volatility():
    events = [_ev("earnings", delta_h=-3.0, vol="medium")]
    mult, _ = entry_size_multiplier(events=events)
    assert mult == 1.0


# ----------------------------------------------------------------------
# EventCalendar.upcoming_events — FOMC arm (no network needed)
# ----------------------------------------------------------------------

def test_upcoming_events_includes_fomc_near_release():
    # Pick a fixed reference 2h before the first known 2026 FOMC date.
    from trade.observe.scanner.event_calendar_client import _FOMC_DATES_2026
    from trade.observe.analysis.session_risk_schedule import _is_us_dst

    date_str = _FOMC_DATES_2026[0]
    seed = datetime.fromisoformat(f"{date_str}T00:00:00+00:00")
    hour = 18 if _is_us_dst(seed) else 19
    release_dt = datetime.fromisoformat(f"{date_str}T{hour:02d}:00:00+00:00")
    ref = release_dt - timedelta(hours=2)

    calendar = EventCalendar(finnhub_api_key=None)  # no Finnhub network
    events = calendar.upcoming_events(window_hours=4.0, now=ref)
    fomc_events = [e for e in events if e["kind"] == "fomc"]
    assert len(fomc_events) >= 1
    fomc = fomc_events[0]
    assert fomc["expected_volatility"] == "high"
    assert 1.0 < fomc["d_to_event_h"] < 3.0


# ----------------------------------------------------------------------
# Cache + Finnhub mocked path
# ----------------------------------------------------------------------

def test_finnhub_cache_uses_cached_result(monkeypatch):
    calendar = EventCalendar(finnhub_api_key="dummy_key")
    call_count = {"n": 0}

    def fake_http_get(url):
        call_count["n"] += 1
        # Pretend MSTR reports today AMC
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return {
            "earningsCalendar": [
                {"symbol": "MSTR", "date": today, "hour": "amc"},
            ]
        }

    monkeypatch.setattr(calendar, "_http_get", fake_http_get)

    e1 = calendar.upcoming_events(window_hours=24.0)
    e2 = calendar.upcoming_events(window_hours=24.0)
    earnings_e1 = [e for e in e1 if e["kind"] == "earnings"]
    assert any(e["ticker"] == "MSTR" and e["expected_volatility"] == "high" for e in earnings_e1)
    # Same window → cached, no additional HTTP call.
    assert call_count["n"] == 1


def test_finnhub_filters_out_non_crypto_tickers(monkeypatch):
    calendar = EventCalendar(finnhub_api_key="dummy_key")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    monkeypatch.setattr(
        calendar,
        "_http_get",
        lambda url: {
            "earningsCalendar": [
                {"symbol": "AAPL", "date": today, "hour": "amc"},
                {"symbol": "COIN", "date": today, "hour": "bmo"},
            ]
        },
    )
    events = calendar.upcoming_events(window_hours=48.0)
    earnings_only = [e for e in events if e["kind"] == "earnings"]
    tickers = {e["ticker"] for e in earnings_only}
    assert "AAPL" not in tickers
    assert "COIN" in tickers


def test_no_finnhub_key_returns_no_earnings():
    calendar = EventCalendar(finnhub_api_key=None)
    events = calendar.upcoming_events(window_hours=48.0)
    assert all(e["kind"] != "earnings" for e in events)


def test_module_level_helper_callable():
    # Sanity: module-level shortcut wires to a default singleton.
    events = upcoming_events(window_hours=1.0)
    assert isinstance(events, list)
