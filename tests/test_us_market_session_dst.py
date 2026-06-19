"""F-2 (2026-06-11): NYSE session classification must be DST-correct.

The old code hardcoded NYSE open at 14:30 UTC (EST winter), which mislabeled the
first/last hour of the session during EDT (summer). These tests pin the boundary
behavior using America/New_York local time so DST is handled correctly.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from engine.observe.scanner.us_market_client import _classify_session

NY = ZoneInfo("America/New_York")


def _ny(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=NY)


def test_edt_summer_open_is_regular():
    # 2026-06-10 is a Wednesday in EDT. 09:31 local = regular session.
    assert _classify_session(_ny(2026, 6, 10, 9, 31), local=True) == "regular"


def test_edt_summer_just_before_open_is_premarket():
    assert _classify_session(_ny(2026, 6, 10, 9, 29), local=True) == "pre_market"


def test_edt_summer_close_boundary_is_after_hours():
    assert _classify_session(_ny(2026, 6, 10, 16, 1), local=True) == "after_hours"


def test_est_winter_open_is_regular():
    # 2026-01-07 is a Wednesday in EST.
    assert _classify_session(_ny(2026, 1, 7, 9, 31), local=True) == "regular"


def test_weekend_is_closed():
    # 2026-06-13 is a Saturday.
    assert _classify_session(_ny(2026, 6, 13, 11, 0), local=True) == "closed"


def test_overnight_is_closed():
    assert _classify_session(_ny(2026, 6, 10, 2, 0), local=True) == "closed"


def test_utc_fallback_matches_est_offsets():
    # When tz database is unavailable, the UTC fallback uses EST-winter offsets:
    # 14:30 UTC open. 14:31 UTC on a weekday = regular.
    assert _classify_session(datetime(2026, 1, 7, 14, 31), local=False) == "regular"
    assert _classify_session(datetime(2026, 1, 7, 14, 29), local=False) == "pre_market"
