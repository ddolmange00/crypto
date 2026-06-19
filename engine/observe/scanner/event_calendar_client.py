"""Economic event calendar client.

Combines two sources:
1. Hardcoded FOMC schedule (most important, always available)
2. Investing.com economic calendar via free RSS/HTML scrape (best-effort)
3. FRED API for actual data release values (requires free FRED_API_KEY env var)

Events are returned in the format expected by engine.observe.analysis.market_bias.macro_bias:
    {
        "name": str,
        "event_key": str,         # matches event_hierarchy.py keys
        "impact": int,            # 1-5 (5 = highest)
        "minutes_to_release": float,  # negative = already released
        "direction": str,         # "risk_on" | "risk_off" | ""
        "surprise_score": float,  # 0.0 = no surprise, >0 = beat, <0 = miss
        "timestamp": str,         # ISO-8601 of release time
    }
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

_FRED_BASE = "https://api.fred.stlouisfed.org/series"
_DEFAULT_TIMEOUT = 8

# FOMC 2025 meeting dates (decision day, 19:00 UTC / 2:00 PM ET)
# Source: federalreserve.gov — update annually
_FOMC_DATES_2025 = [
    "2025-01-29",
    "2025-03-19",
    "2025-05-07",
    "2025-06-18",
    "2025-07-30",
    "2025-09-17",
    "2025-10-29",
    "2025-12-10",
]

# FOMC 2026 meeting dates (approximate, update when official schedule releases)
_FOMC_DATES_2026 = [
    "2026-01-28",
    "2026-03-18",
    "2026-04-29",
    "2026-06-17",
    "2026-07-29",
    "2026-09-16",
    "2026-10-28",
    "2026-12-09",
]

_ALL_FOMC = _FOMC_DATES_2025 + _FOMC_DATES_2026

# High-impact FRED series for surprise calculation
# series_id -> (event_key, impact, "risk_on_if_beats" or "risk_off_if_beats")
_FRED_SERIES: Dict[str, Tuple[str, int, str]] = {
    "CPIAUCSL": ("cpi", 5, "risk_off_if_beats"),        # Headline CPI
    "CPILFESL": ("core_cpi", 4, "risk_off_if_beats"),  # Core CPI (ex food & energy)
    "PAYEMS": ("nfp", 5, "risk_on_if_beats"),          # Nonfarm Payrolls
    "PCEPILFE": ("core_pce", 5, "risk_off_if_beats"),  # Core PCE (Fed preferred gauge)
    "PPIFIS": ("ppi", 4, "risk_off_if_beats"),         # PPI final demand
    "GDP": ("gdp", 4, "risk_on_if_beats"),
    "UMCSENT": ("consumer_sentiment", 3, "risk_on_if_beats"),  # U Michigan
}


class EventCalendarClient:
    """Economic event calendar combining hardcoded FOMC + FRED actual data.

    The core value is knowing:
    - How many minutes until the next high-impact event (stand_down logic)
    - Whether a recently-released event beat/missed expectations (direction)
    """

    def __init__(self, cache_ttl_seconds: int = 900) -> None:
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self._fred_key: Optional[str] = os.getenv("FRED_API_KEY")

    def get_macro_events(self, lookahead_hours: int = 4) -> List[Dict[str, Any]]:
        """Return relevant macro events within the lookahead window.

        Includes events that happened recently (negative minutes_to_release)
        so that direction/surprise can influence bias scoring.
        """
        key = f"macro_events:{lookahead_hours}"
        cached = self._get_cache(key)
        if cached is not None:
            return cached

        events: List[Dict[str, Any]] = []
        now = datetime.now(timezone.utc)

        fomc_event = self._next_fomc_event(now, lookahead_hours)
        if fomc_event:
            events.append(fomc_event)

        if self._fred_key:
            fred_events = self._get_fred_recent_events(now, lookahead_hours)
            events.extend(fred_events)

        self._set_cache(key, events)
        return events

    # ------------------------------------------------------------------
    # FOMC schedule
    # ------------------------------------------------------------------

    def _next_fomc_event(
        self, now: datetime, lookahead_hours: int
    ) -> Optional[Dict[str, Any]]:
        from engine.observe.analysis.session_risk_schedule import _is_us_dst

        for date_str in _ALL_FOMC:
            # 14:00 ET → EDT 18:00 UTC / EST 19:00 UTC (DST 반영)
            release_naive = datetime.fromisoformat(f"{date_str}T00:00:00+00:00")
            fomc_hour = 18 if _is_us_dst(release_naive) else 19
            release_dt = datetime.fromisoformat(
                f"{date_str}T{fomc_hour:02d}:00:00+00:00"
            )
            delta_minutes = (release_dt - now).total_seconds() / 60
            # Include if within lookahead window OR released in last 60 minutes
            if -60 <= delta_minutes <= lookahead_hours * 60:
                return {
                    "name": "FOMC Rate Decision",
                    "event_key": "fomc",
                    "impact": 5,
                    "minutes_to_release": round(delta_minutes, 1),
                    "direction": "",
                    "surprise_score": 0.0,
                    "timestamp": release_dt.isoformat(),
                    "ttl_minutes": 24 * 60,
                }
        return None

    # ------------------------------------------------------------------
    # FRED actual data
    # ------------------------------------------------------------------

    def _get_fred_recent_events(self, now: datetime, lookahead_hours: int = 4) -> List[Dict[str, Any]]:
        """Fetch recent FRED releases and compute surprise vs prior."""
        events: List[Dict[str, Any]] = []
        if not self._fred_key:
            return events

        for series_id, (event_key, impact, direction_rule) in _FRED_SERIES.items():
            try:
                observations = self._fred_observations(series_id, limit=3)
                if not observations or len(observations) < 2:
                    continue
                latest = observations[-1]
                prior = observations[-2]
                release_date_str = latest.get("date", "")
                if not release_date_str:
                    continue
                # UMCSENT (U Michigan): 10:00 AM ET = 15:00 UTC
                # All other FRED releases: 08:30 AM ET = 13:30 UTC
                release_time = "T15:00:00+00:00" if series_id == "UMCSENT" else "T13:30:00+00:00"
                release_dt = datetime.fromisoformat(
                    f"{release_date_str}{release_time}"
                )
                delta_minutes = (release_dt - now).total_seconds() / 60
                if not (-4 * 60 <= delta_minutes <= lookahead_hours * 60):
                    continue

                curr_val = _safe_float(latest.get("value"))
                prev_val = _safe_float(prior.get("value"))
                if curr_val is None or prev_val is None:
                    continue

                surprise = curr_val - prev_val
                surprise_norm = (
                    round(surprise / abs(prev_val), 3) if prev_val != 0 else 0.0
                )
                direction = _map_direction(direction_rule, surprise)
                events.append(
                    {
                        "name": event_key.upper().replace("_", " "),
                        "event_key": event_key,
                        "impact": impact,
                        "minutes_to_release": round(delta_minutes, 1),
                        "direction": direction,
                        "surprise_score": surprise_norm,
                        "timestamp": release_dt.isoformat(),
                        "ttl_minutes": _EVENT_TTL.get(event_key, 8 * 60),
                    }
                )
            except Exception:  # noqa: BLE001
                continue

        return events

    def _fred_observations(
        self, series_id: str, limit: int = 3
    ) -> Optional[List[Dict[str, Any]]]:
        if not self._fred_key:
            return None
        url = (
            f"{_FRED_BASE}/observations"
            f"?series_id={series_id}"
            f"&api_key={self._fred_key}"
            f"&file_type=json"
            f"&limit={limit}"
            f"&sort_order=desc"
        )
        raw = self._http_get(url)
        if raw is None:
            return None
        observations = raw.get("observations", [])
        return list(reversed(observations))

    # ------------------------------------------------------------------
    # HTTP helper
    # ------------------------------------------------------------------

    def _http_get(self, url: str) -> Any:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "CryptoProject/1.0"},
            )
            with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError):
            return None

    def _get_cache(self, key: str) -> Any:
        entry = self._cache.get(key)
        if entry is None:
            return None
        ts, value = entry
        if time.monotonic() - ts > self._cache_ttl:
            del self._cache[key]
            return None
        return value

    def _set_cache(self, key: str, value: Any) -> None:
        self._cache[key] = (time.monotonic(), value)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

_EVENT_TTL: Dict[str, int] = {
    "fomc": 24 * 60,
    "cpi": 12 * 60,
    "core_cpi": 8 * 60,
    "core_pce": 12 * 60,
    "nfp": 8 * 60,
    "ppi": 8 * 60,
    "gdp": 8 * 60,
    "consumer_sentiment": 4 * 60,
}


def _safe_float(value: Any) -> Optional[float]:
    if value is None or value == ".":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _map_direction(rule: str, surprise: float) -> str:
    if abs(surprise) < 1e-9:
        return ""
    beat = surprise > 0
    if rule == "risk_on_if_beats":
        return "risk_on" if beat else "risk_off"
    if rule == "risk_off_if_beats":
        # e.g., CPI beat (higher) = inflation concern = risk_off for crypto
        return "risk_off" if beat else "risk_on"
    return ""
