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
from typing import Any, Dict, List, Optional, Tuple, Union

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

# ── BLS 발표 일정 (offline 감지 SSOT — FOMC 와 동일 패턴) ─────────────────
# Source: bls.gov/schedule/news_release/{cpi,empsit}.htm — 연간 갱신.
# 시각: 08:30 ET (EDT=12:30 UTC / EST=13:30 UTC). 세션 BLOCK 은 날짜 멤버십 +
# session_risk_schedule 의 시간창이 담당. FRED 는 발표 *후* surprise 전용(네트워크).
# CPI = Consumer Price Index release day (reference month 아님).
_CPI_DATES_2025 = [
    "2025-01-15",
    "2025-02-12",
    "2025-03-12",
    "2025-04-10",
    "2025-05-13",
    "2025-06-11",
    "2025-07-15",
    "2025-08-12",
    "2025-09-11",
    "2025-10-15",
    "2025-11-13",
    "2025-12-18",
]
_CPI_DATES_2026 = [
    "2026-01-13",  # Dec 2025 CPI
    "2026-02-13",
    "2026-03-11",
    "2026-04-10",
    "2026-05-12",
    "2026-06-10",
    "2026-07-14",  # June 2026 CPI (BLS)
    "2026-08-12",
    "2026-09-11",
    "2026-10-14",
    "2026-11-10",
    "2026-12-10",
]
# NFP = Employment Situation (nonfarm payrolls) release day
_NFP_DATES_2025 = [
    "2025-01-10",
    "2025-02-07",
    "2025-03-07",
    "2025-04-04",
    "2025-05-02",
    "2025-06-06",
    "2025-07-03",
    "2025-08-01",
    "2025-09-05",
    "2025-10-03",
    "2025-11-07",
    "2025-12-16",
]
_NFP_DATES_2026 = [
    "2026-01-09",  # Dec 2025
    "2026-02-11",
    "2026-03-06",
    "2026-04-03",
    "2026-05-08",
    "2026-06-05",
    "2026-07-02",
    "2026-08-07",
    "2026-09-04",
    "2026-10-02",
    "2026-11-06",
    "2026-12-04",
]

_ALL_CPI = frozenset(_CPI_DATES_2025 + _CPI_DATES_2026)
_ALL_NFP = frozenset(_NFP_DATES_2025 + _NFP_DATES_2026)
_ALL_MAJOR_ECON = _ALL_CPI | _ALL_NFP  # session BLOCK 날짜 집합 (CPI+NFP)


def is_major_econ_release_day(day: Any) -> bool:
    """UTC date (date/datetime/ISO 'YYYY-MM-DD') 가 BLS CPI 또는 NFP 발표일인지.

    네트워크 0 · hot-path 안전. session_risk_schedule.resolve_event_flags SSOT.
    """
    if day is None:
        return False
    if hasattr(day, "date") and callable(day.date):
        try:
            day = day.date()
        except Exception:  # noqa: BLE001
            pass
    if hasattr(day, "isoformat") and not isinstance(day, str):
        try:
            s = day.isoformat()
        except Exception:  # noqa: BLE001
            return False
    else:
        s = str(day).strip()[:10]
    return s in _ALL_MAJOR_ECON


def major_econ_kind_on(day: Any) -> Optional[str]:
    """발표일 kind: 'cpi' | 'nfp' | 'cpi+nfp' | None (동시 발표 희귀 시 합침)."""
    if day is None:
        return None
    if hasattr(day, "date") and callable(day.date):
        try:
            day = day.date()
        except Exception:  # noqa: BLE001
            pass
    if hasattr(day, "isoformat") and not isinstance(day, str):
        try:
            s = day.isoformat()[:10]
        except Exception:  # noqa: BLE001
            return None
    else:
        s = str(day).strip()[:10]
    c, n = s in _ALL_CPI, s in _ALL_NFP
    if c and n:
        return "cpi+nfp"
    if c:
        return "cpi"
    if n:
        return "nfp"
    return None


# High-impact FRED series for surprise calculation
# series_id -> (event_key, impact, "risk_on_if_beats" or "risk_off_if_beats")
# ⚠️ FRED 관측 date = 대상 기간(월) 라벨이지 BLS *발표일* 이 아님.
#    발표 시각 감지 = 위 offline 일정. FRED = 발표 후 수치 surprise 전용.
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

        소스 분리:
          1) offline 일정 — FOMC + BLS CPI/NFP (발표 *시각* · 네트워크 0)
          2) FRED — 키 있을 때 발표 *후* surprise/direction (네트워크; 실패 시 silent)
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

        events.extend(self._scheduled_bls_events(now, lookahead_hours))

        if self._fred_key:
            fred_events = self._get_fred_recent_events(now, lookahead_hours)
            # offline 일정과 event_key 중복 시 FRED(surprise) 우선 병합
            by_key: Dict[str, Dict[str, Any]] = {
                str(e.get("event_key") or e.get("name")): e for e in events
            }
            for fe in fred_events:
                k = str(fe.get("event_key") or fe.get("name"))
                if k in by_key:
                    # 스케줄 시각 유지 + surprise/direction 덮어쓰기
                    base = dict(by_key[k])
                    base["direction"] = fe.get("direction") or base.get("direction") or ""
                    base["surprise_score"] = fe.get("surprise_score", 0.0)
                    by_key[k] = base
                else:
                    by_key[k] = fe
            events = list(by_key.values())

        self._set_cache(key, events)
        return events

    # ------------------------------------------------------------------
    # FOMC schedule
    # ------------------------------------------------------------------

    def _next_fomc_event(
        self, now: datetime, lookahead_hours: int
    ) -> Optional[Dict[str, Any]]:
        from trade.infra.common.time_utils import is_us_dst as _is_us_dst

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
    # BLS CPI / NFP schedule (offline — release timing)
    # ------------------------------------------------------------------

    def _scheduled_bls_events(
        self, now: datetime, lookahead_hours: int
    ) -> List[Dict[str, Any]]:
        """Hardcoded BLS CPI/NFP release times in the lookahead window.

        08:30 ET → EDT 12:30 UTC / EST 13:30 UTC. Include recently released
        (last 60m) so post-window consumers still see the event.
        """
        from trade.infra.common.time_utils import is_us_dst as _is_us_dst

        out: List[Dict[str, Any]] = []
        for date_str, event_key, name, impact in (
            *[(d, "cpi", "CPI", 5) for d in _ALL_CPI],
            *[(d, "nfp", "NFP", 5) for d in _ALL_NFP],
        ):
            seed = datetime.fromisoformat(f"{date_str}T00:00:00+00:00")
            # 08:30 ET → UTC hour 12 (EDT) / 13 (EST); minutes always 30
            hour = 12 if _is_us_dst(seed) else 13
            release_dt = datetime.fromisoformat(
                f"{date_str}T{hour:02d}:30:00+00:00"
            )
            delta_minutes = (release_dt - now).total_seconds() / 60
            if not (-60 <= delta_minutes <= lookahead_hours * 60):
                continue
            out.append(
                {
                    "name": name,
                    "event_key": event_key,
                    "impact": impact,
                    "minutes_to_release": round(delta_minutes, 1),
                    "direction": "",
                    "surprise_score": 0.0,
                    "timestamp": release_dt.isoformat(),
                    "ttl_minutes": _EVENT_TTL.get(event_key, 8 * 60),
                    "source": "bls_schedule_offline",
                }
            )
        return out

    # ------------------------------------------------------------------
    # FRED actual data (post-release surprise only — not release calendar)
    # ------------------------------------------------------------------

    def _get_fred_recent_events(self, now: datetime, lookahead_hours: int = 4) -> List[Dict[str, Any]]:
        """Fetch recent FRED observations and compute surprise vs prior.

        ⚠️ 발표일 캘린더 아님 — BLS offline 일정(_scheduled_bls_events)이 시각 권위.
        FRED series date 는 대상 월 라벨이라 release day 로 쓰지 말 것.
        """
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
