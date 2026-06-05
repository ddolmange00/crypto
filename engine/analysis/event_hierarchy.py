"""Event severity and TTL policy for market-impacting events."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Mapping, Optional, Sequence


EVENT_SEVERITY = {
    "stablecoin_depeg": 100,
    "exchange_halt": 95,
    "exchange_incident": 95,
    "major_hack": 90,
    "systemic_risk": 90,
    "regulatory_ban": 88,
    "fomc": 85,
    "cpi": 80,
    "ppi": 72,
    "nfp": 72,
    "fed_speech": 75,
    "powell_speech": 78,
    "nvda_earnings": 60,
    "tsla_earnings": 55,
    "mega_tech_earnings": 55,
    "trump_tweet": 30,
    "musk_tweet": 30,
}

EVENT_TTL_MINUTES = {
    "stablecoin_depeg": 7 * 24 * 60,
    "exchange_halt": 7 * 24 * 60,
    "exchange_incident": 24 * 60,
    "major_hack": 3 * 24 * 60,
    "systemic_risk": 3 * 24 * 60,
    "regulatory_ban": 3 * 24 * 60,
    "fomc": 24 * 60,
    "cpi": 12 * 60,
    "ppi": 8 * 60,
    "nfp": 8 * 60,
    "fed_speech": 6 * 60,
    "powell_speech": 8 * 60,
    "nvda_earnings": 24 * 60,
    "tsla_earnings": 12 * 60,
    "mega_tech_earnings": 12 * 60,
    "trump_tweet": 90,
    "musk_tweet": 90,
}

DEFAULT_EVENT_SEVERITY = 20
DEFAULT_EVENT_TTL_MINUTES = 60
STAND_DOWN_SEVERITY = 85


def normalize_event_key(event: Mapping[str, object]) -> str:
    raw = (
        event.get("event_key")
        or event.get("rulebook_key")
        or event.get("topic")
        or event.get("name")
        or event.get("type")
        or ""
    )
    key = str(raw).strip().lower().replace(" ", "_").replace("-", "_")
    if "powell" in key:
        return "powell_speech"
    if "fomc" in key:
        return "fomc"
    if "cpi" in key:
        return "cpi"
    if "ppi" in key:
        return "ppi"
    if "nonfarm" in key or "nfp" in key:
        return "nfp"
    if "fed" in key and "speech" in key:
        return "fed_speech"
    if "trump" in key:
        return "trump_tweet"
    if "musk" in key or "elon" in key:
        return "musk_tweet"
    if key in {"exchange_halt", "exchange_incident", "stablecoin_depeg", "major_hack"}:
        return key
    ticker = str(event.get("ticker") or "").strip().lower()
    if ticker == "nvda" and "earn" in key:
        return "nvda_earnings"
    if ticker == "tsla" and "earn" in key:
        return "tsla_earnings"
    tier = str(event.get("tier") or "").strip().lower()
    if "earn" in key and tier in {"mega", "mega_tech"}:
        return "mega_tech_earnings"
    return key or "unknown"


def event_severity(event: Mapping[str, object]) -> int:
    raw = event.get("severity")
    if raw is not None:
        try:
            return max(0, min(100, int(float(raw))))
        except (TypeError, ValueError):
            pass
    key = normalize_event_key(event)
    return EVENT_SEVERITY.get(key, DEFAULT_EVENT_SEVERITY)


def event_ttl_minutes(event: Mapping[str, object]) -> int:
    raw = event.get("ttl_minutes")
    if raw is not None:
        try:
            return max(1, int(float(raw)))
        except (TypeError, ValueError):
            pass
    key = normalize_event_key(event)
    return EVENT_TTL_MINUTES.get(key, DEFAULT_EVENT_TTL_MINUTES)


def parse_event_time(value: object) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        timestamp = float(value)
    except (TypeError, ValueError):
        timestamp = None
    if timestamp is not None:
        # Treat large numeric values as epoch seconds.
        if timestamp > 10_000_000:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc)
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        normalized = text.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def event_is_active(
    event: Mapping[str, object],
    now: Optional[datetime] = None,
) -> bool:
    event_time = parse_event_time(
        event.get("timestamp") or event.get("occurred_at") or event.get("time")
    )
    if event_time is None:
        return True
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current - event_time <= timedelta(minutes=event_ttl_minutes(event))


def filter_active_events(
    events: Sequence[Mapping[str, object]],
    now: Optional[datetime] = None,
) -> tuple[Mapping[str, object], ...]:
    return tuple(event for event in events if event_is_active(event, now=now))
