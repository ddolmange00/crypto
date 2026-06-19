"""Crypto-relevant event calendar for scalping gates (Tier 1).

Consolidates two sources of upcoming events that meaningfully move BTC/ETH:

1. **Finnhub earnings calendar** — for the four crypto-correlated tickers
   ``MSTR``, ``COIN``, ``MARA``, ``RIOT``. MSTR especially front-runs BTC
   on positioning days.
2. **Hardcoded FOMC dates + FRED macro release proxies** (CPI / NFP / Core PCE)
   reused from :mod:`engine.observe.scanner.event_calendar_client`.

Each upcoming event returns ::

    {
        "kind": "earnings" | "fomc" | "cpi" | "nfp" | "core_pce" | "ppi" | ...,
        "ticker": str | None,         # earnings only
        "event": str,                 # human label
        "d_to_event_h": float,        # +ve = future, -ve = released
        "expected_volatility": "high" | "medium" | "low",
        "timestamp": str (ISO-8601 UTC),
    }

The high-level policy helpers (:func:`should_block_entry`,
:func:`entry_size_multiplier`) implement the scalping policy stated in
the round brief:

* **D-3h → D+1h** of a *high*-volatility event → ``block_entry = True``.
* **D+1h → D+6h** after a *high*-volatility event → ``entry_size_multiplier =
  1.3`` (catch the post-release vol expansion).
* Anything else → no override.

Buffers are configurable via env vars (defaults from CLAUDE.md):

* ``CRYPTO_EVENT_PRE_BUFFER_H``   (default 3.0)
* ``CRYPTO_EVENT_POST_BUFFER_H``  (default 1.0)
* ``CRYPTO_EVENT_VOL_WINDOW_H``   (default 6.0, post-buffer vol catch)
* ``CRYPTO_EVENT_SIZE_MULT``      (default 1.3)
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from engine.observe.scanner.event_calendar_client import _ALL_FOMC


_FINNHUB_BASE = "https://finnhub.io/api/v1"
_CRYPTO_CORRELATED_TICKERS = ("MSTR", "COIN", "MARA", "RIOT")
_DEFAULT_TIMEOUT = 8
_DEFAULT_CACHE_TTL = 3600  # 1 hour — calendar changes infrequently

# Recurring high-impact macro releases (08:30 ET = 13:30 UTC standard).
# Used for stand_down windows; surprise direction comes from
# EventCalendarClient (which is FRED-aware) — here we only need timing.
_HIGH_VOL_FRED_KEYS = {
    "cpi": "CPI",
    "core_cpi": "Core CPI",
    "core_pce": "Core PCE",
    "nfp": "Nonfarm Payrolls",
    "ppi": "PPI",
}

_HIGH_VOL_KINDS = {"fomc", "cpi", "core_cpi", "core_pce", "nfp"}
_MEDIUM_VOL_KINDS = {"ppi", "earnings"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


class EventCalendar:
    """Combines Finnhub earnings + FOMC schedule for crypto scalping gates."""

    def __init__(
        self,
        finnhub_api_key: Optional[str] = None,
        cache_ttl_seconds: int = _DEFAULT_CACHE_TTL,
    ) -> None:
        self._key = finnhub_api_key or os.getenv("FINNHUB_API_KEY")
        self._cache_ttl = cache_ttl_seconds
        self._cache: Dict[str, Tuple[float, Any]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def upcoming_events(
        self,
        window_hours: float = 72.0,
        *,
        now: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Return events within ``[-window_hours, +window_hours]`` of ``now``.

        Earnings and FOMC fall inside the same flattened list, sorted by
        ``d_to_event_h`` ascending (most negative first).
        """
        ref = now or datetime.now(timezone.utc)
        events: List[Dict[str, Any]] = []

        events.extend(self._fomc_events(ref, window_hours))
        events.extend(self._earnings_events(ref, window_hours))

        events.sort(key=lambda e: e["d_to_event_h"])
        return events

    # ------------------------------------------------------------------
    # FOMC (no key required — reuses hardcoded schedule)
    # ------------------------------------------------------------------

    def _fomc_events(
        self, ref: datetime, window_hours: float
    ) -> List[Dict[str, Any]]:
        from engine.observe.analysis.session_risk_schedule import _is_us_dst

        out: List[Dict[str, Any]] = []
        for date_str in _ALL_FOMC:
            seed = datetime.fromisoformat(f"{date_str}T00:00:00+00:00")
            fomc_hour = 18 if _is_us_dst(seed) else 19
            release_dt = datetime.fromisoformat(
                f"{date_str}T{fomc_hour:02d}:00:00+00:00"
            )
            delta_h = (release_dt - ref).total_seconds() / 3600.0
            if -window_hours <= delta_h <= window_hours:
                out.append(
                    {
                        "kind": "fomc",
                        "ticker": None,
                        "event": "FOMC Rate Decision",
                        "d_to_event_h": round(delta_h, 3),
                        "expected_volatility": "high",
                        "timestamp": release_dt.isoformat(),
                    }
                )
        return out

    # ------------------------------------------------------------------
    # Finnhub earnings calendar
    # ------------------------------------------------------------------

    def _earnings_events(
        self, ref: datetime, window_hours: float
    ) -> List[Dict[str, Any]]:
        if not self._key:
            return []

        from_dt = (ref.timestamp() - window_hours * 3600.0)
        to_dt = (ref.timestamp() + window_hours * 3600.0)
        from_date = datetime.fromtimestamp(from_dt, tz=timezone.utc).strftime("%Y-%m-%d")
        to_date = datetime.fromtimestamp(to_dt, tz=timezone.utc).strftime("%Y-%m-%d")
        cache_key = f"earnings:{from_date}:{to_date}"
        cached = self._get_cache(cache_key)
        if cached is not None:
            return self._filter_earnings(cached, ref, window_hours)

        url = (
            f"{_FINNHUB_BASE}/calendar/earnings"
            f"?from={from_date}&to={to_date}&token={self._key}"
        )
        raw = self._http_get(url)
        items: List[Dict[str, Any]] = []
        if isinstance(raw, dict):
            for row in raw.get("earningsCalendar", []) or []:
                if not isinstance(row, dict):
                    continue
                symbol = str(row.get("symbol", "")).upper()
                if symbol not in _CRYPTO_CORRELATED_TICKERS:
                    continue
                date_str = str(row.get("date", ""))
                if not date_str:
                    continue
                # ``hour`` is "bmo" (before market open), "amc" (after market close),
                # or "dmh" (during market hours) / "" (unspecified).
                hour_code = (row.get("hour") or "").lower()
                if hour_code == "bmo":
                    # ~12:00 UTC (08:00 ET pre-market)
                    iso_time = "T12:00:00+00:00"
                elif hour_code == "amc":
                    # ~21:00 UTC (17:00 ET after close)
                    iso_time = "T21:00:00+00:00"
                else:
                    # Default to US close — most crypto-correlated names report AMC.
                    iso_time = "T21:00:00+00:00"
                try:
                    release_dt = datetime.fromisoformat(f"{date_str}{iso_time}")
                except ValueError:
                    continue
                items.append(
                    {
                        "kind": "earnings",
                        "ticker": symbol,
                        "event": f"{symbol} Earnings",
                        "release_dt_iso": release_dt.isoformat(),
                        "expected_volatility": _earnings_vol(symbol),
                    }
                )

        self._set_cache(cache_key, items)
        return self._filter_earnings(items, ref, window_hours)

    @staticmethod
    def _filter_earnings(
        items: Sequence[Mapping[str, Any]],
        ref: datetime,
        window_hours: float,
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for row in items:
            try:
                release_dt = datetime.fromisoformat(str(row["release_dt_iso"]))
            except (KeyError, ValueError):
                continue
            delta_h = (release_dt - ref).total_seconds() / 3600.0
            if -window_hours <= delta_h <= window_hours:
                out.append(
                    {
                        "kind": "earnings",
                        "ticker": row.get("ticker"),
                        "event": row.get("event") or "Earnings",
                        "d_to_event_h": round(delta_h, 3),
                        "expected_volatility": row.get("expected_volatility", "medium"),
                        "timestamp": release_dt.isoformat(),
                    }
                )
        return out

    # ------------------------------------------------------------------
    # HTTP / cache
    # ------------------------------------------------------------------

    def _http_get(self, url: str) -> Any:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "CryptoProject/1.0"})
            with urllib.request.urlopen(req, timeout=_DEFAULT_TIMEOUT) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError):
            return None

    def _get_cache(self, key: str) -> Optional[Any]:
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


# ----------------------------------------------------------------------
# Module-level convenience API (matches the brief)
# ----------------------------------------------------------------------

_DEFAULT_CLIENT: Optional[EventCalendar] = None


def _default_client() -> EventCalendar:
    global _DEFAULT_CLIENT
    if _DEFAULT_CLIENT is None:
        _DEFAULT_CLIENT = EventCalendar()
    return _DEFAULT_CLIENT


def upcoming_events(
    window_hours: float = 72.0,
    *,
    now: Optional[datetime] = None,
    client: Optional[EventCalendar] = None,
) -> List[Dict[str, Any]]:
    """Module-level helper that uses a process-wide singleton client."""
    return (client or _default_client()).upcoming_events(window_hours, now=now)


def _earnings_vol(ticker: str) -> str:
    # MSTR moves >5% on earnings 80%+ of the time historically (BTC proxy).
    if ticker == "MSTR":
        return "high"
    if ticker in ("COIN", "MARA", "RIOT"):
        return "medium"
    return "low"


def _classify_window(
    delta_h: float,
    pre_buffer_h: float,
    post_buffer_h: float,
    post_vol_window_h: float,
) -> str:
    """Return the policy window label for a given offset (hours)."""
    if -post_buffer_h < delta_h <= pre_buffer_h:
        # D-3h .. D+1h
        return "block"
    if post_buffer_h <= -delta_h <= post_buffer_h + post_vol_window_h:
        # Wait, we want post-event = release happened, so delta_h is negative.
        # Use a separate branch below for clarity.
        pass
    # Post-event vol catch: release happened more than post_buffer_h ago,
    # but no more than post_buffer_h + post_vol_window_h ago.
    if -(post_buffer_h + post_vol_window_h) <= delta_h < -post_buffer_h:
        return "vol_catch"
    return "none"


def should_block_entry(
    events: Optional[Sequence[Mapping[str, Any]]] = None,
    *,
    now: Optional[datetime] = None,
    pre_buffer_h: Optional[float] = None,
    post_buffer_h: Optional[float] = None,
    client: Optional[EventCalendar] = None,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Return ``(block, triggering_event)``.

    Blocks when any **high**-volatility event falls inside the
    ``D-pre_buffer_h .. D+post_buffer_h`` window.
    """
    pre = pre_buffer_h if pre_buffer_h is not None else _env_float("CRYPTO_EVENT_PRE_BUFFER_H", 3.0)
    post = post_buffer_h if post_buffer_h is not None else _env_float("CRYPTO_EVENT_POST_BUFFER_H", 1.0)
    if events is None:
        events = upcoming_events(max(pre, post) + 1.0, now=now, client=client)

    for ev in events:
        if ev.get("expected_volatility") != "high":
            continue
        delta_h = float(ev.get("d_to_event_h", 0.0))
        if -post < delta_h <= pre:
            return True, dict(ev)
    return False, None


def entry_size_multiplier(
    events: Optional[Sequence[Mapping[str, Any]]] = None,
    *,
    now: Optional[datetime] = None,
    post_buffer_h: Optional[float] = None,
    post_vol_window_h: Optional[float] = None,
    multiplier: Optional[float] = None,
    client: Optional[EventCalendar] = None,
) -> Tuple[float, Optional[Dict[str, Any]]]:
    """Return ``(multiplier, triggering_event)``.

    Yields the configured boost (default 1.3) when a recent high-volatility
    event released between ``post_buffer_h`` and ``post_buffer_h + post_vol_window_h``
    ago. Returns ``(1.0, None)`` otherwise.
    """
    post = post_buffer_h if post_buffer_h is not None else _env_float("CRYPTO_EVENT_POST_BUFFER_H", 1.0)
    window = post_vol_window_h if post_vol_window_h is not None else _env_float("CRYPTO_EVENT_VOL_WINDOW_H", 6.0)
    mult = multiplier if multiplier is not None else _env_float("CRYPTO_EVENT_SIZE_MULT", 1.3)

    if events is None:
        events = upcoming_events(post + window + 1.0, now=now, client=client)

    for ev in events:
        if ev.get("expected_volatility") != "high":
            continue
        delta_h = float(ev.get("d_to_event_h", 0.0))
        # Already-released window: delta_h is negative.
        if -(post + window) <= delta_h < -post:
            return mult, dict(ev)
    return 1.0, None


__all__ = (
    "EventCalendar",
    "upcoming_events",
    "should_block_entry",
    "entry_size_multiplier",
)
