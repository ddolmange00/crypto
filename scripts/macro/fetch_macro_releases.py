#!/usr/bin/env python3
"""Collect official US macro releases into the Desk's observation-only PIT store.

The trading hazard calendar remains authoritative until a separately reviewed schedule receipt is
promoted.  This producer records official actuals and a clearly-labelled supplemental consensus;
it never edits ``macro_calendar.py`` and never imports an order, account, or broker adapter.
"""

from __future__ import annotations

import argparse
import email.utils
import json
import math
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


PROJECT_ROOT = Path(__file__).resolve().parents[2]
AUTO_TRADE_SRC = PROJECT_ROOT / "00_auto_trade" / "src"
for candidate in (PROJECT_ROOT, AUTO_TRADE_SRC):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from auto_trade.infra.briefing_observations import BriefingObservationStore
from auto_trade.observe.macro_calendar import all_events


_BLS_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
_BLS_ICS_URL = "https://www.bls.gov/schedule/news_release/bls.ics"
_SUPPLEMENTAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
_MAX_RESPONSE_BYTES = 2_000_000
_UA = "crypto-desk/1.0 (observation-only; public macro releases)"
_BLS_SERIES = (
    "CUUR0000SA0",      # CPI-U all items index
    "CUSR0000SA0L1E",  # seasonally-adjusted CPI-U less food and energy
    "CES0000000001",   # total nonfarm payrolls, thousands
    "LNS14000000",     # unemployment rate
    "CES0500000003",   # average hourly earnings
)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value).isoformat()


def _parse_iso(value: str) -> datetime:
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    return _utc(parsed)


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    raw = str(value).strip().replace(",", "")
    multiplier = 1.0
    if raw.endswith("%"):
        raw = raw[:-1]
    elif raw.upper().endswith("K"):
        raw, multiplier = raw[:-1], 1.0
    elif raw.upper().endswith("M"):
        raw, multiplier = raw[:-1], 1000.0
    try:
        number = float(raw) * multiplier
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _canonical_event_id(kind: str, reference_period: str) -> str:
    publisher = "FED" if kind == "FOMC" else "BLS"
    return f"US:{publisher}:{kind}:{reference_period}"


def _previous_month(value: datetime) -> str:
    year = value.year if value.month > 1 else value.year - 1
    month = value.month - 1 if value.month > 1 else 12
    return f"{year:04d}-{month:02d}"


def merge_release_rows(
    official: Iterable[Mapping[str, Any]],
    supplemental: Iterable[Mapping[str, Any]],
    *,
    release_time: str,
) -> list[dict[str, Any]]:
    """Merge a supplemental survey without allowing post-release look-ahead.

    ``actual`` is never accepted from the supplemental export.  The caller supplies the release
    instant being merged; a forecast captured at or after that instant is discarded.
    """

    released = _parse_iso(release_time)
    by_id = {str(row["event_id"]): dict(row) for row in official}
    for candidate in supplemental:
        event_id = str(candidate.get("event_id") or "")
        if not event_id or event_id not in by_id:
            continue
        target = by_id[event_id]
        captured_raw = candidate.get("consensus_captured_at_utc")
        try:
            captured = _parse_iso(str(captured_raw))
        except (TypeError, ValueError):
            captured = None
        if captured is not None and captured < released:
            target["survey_consensus"] = _number(candidate.get("survey_consensus"))
            target["consensus_source"] = candidate.get("consensus_source")
            target["consensus_captured_at_utc"] = captured.isoformat()
        else:
            target["survey_consensus"] = None
            target["consensus_source"] = None
            target["consensus_captured_at_utc"] = None
    for row in by_id.values():
        row["quality"] = (
            "OFFICIAL_ACTUAL_SUPPLEMENTAL_CONSENSUS"
            if row.get("actual") is not None and row.get("survey_consensus") is not None
            else (
                "SUPPLEMENTAL_CONSENSUS_SCHEDULE"
                if row.get("actual") is None and row.get("survey_consensus") is not None
                else "OFFICIAL_ONLY"
            )
        )
    return sorted(
        by_id.values(), key=lambda row: (str(row.get("scheduled_at_utc") or ""), row["event_id"])
    )


def _fetch_json(
    url: str,
    payload: Mapping[str, Any] | None = None,
    *,
    timeout: float = 15.0,
) -> tuple[dict[str, Any] | list[Any], bytes]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"User-Agent": _UA, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("macro response exceeded size cap")
    decoded = json.loads(raw.decode("utf-8"))
    if not isinstance(decoded, (dict, list)):
        raise ValueError("macro response must be an object or list")
    return decoded, raw


def _fetch_bytes(url: str, *, timeout: float = 15.0) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": _UA, "Accept": "text/calendar,text/plain"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise ValueError("macro response exceeded size cap")
    return raw


def _retry_after(exc: urllib.error.HTTPError, now: datetime) -> str | None:
    raw = str((exc.headers or {}).get("Retry-After") or "").strip()
    if not raw:
        return None
    try:
        retry = _utc(now) + timedelta(seconds=max(0, int(raw)))
    except ValueError:
        try:
            retry = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None
        if retry is None:
            return None
        if retry.tzinfo is None:
            retry = retry.replace(tzinfo=timezone.utc)
    return _iso(retry)


def _unfold_ics(raw: bytes) -> list[str]:
    lines: list[str] = []
    for line in raw.decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n"):
        if line.startswith((" ", "\t")) and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def _ics_datetime(key: str, value: str) -> datetime:
    tz_name = None
    for part in key.split(";")[1:]:
        if part.upper().startswith("TZID="):
            tz_name = part.split("=", 1)[1]
    raw = value.strip()
    if raw.endswith("Z"):
        return datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    parsed = datetime.strptime(raw, "%Y%m%dT%H%M%S")
    return parsed.replace(tzinfo=ZoneInfo(tz_name or "America/New_York")).astimezone(
        timezone.utc
    )


def build_bls_schedule_rows(raw: bytes, *, now: datetime) -> list[dict[str, Any]]:
    """Parse official BLS ICS events without making them trading-calendar authority."""
    events: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in _unfold_ics(raw):
        if line == "BEGIN:VEVENT":
            current = {}
            continue
        if line == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
            continue
        if current is None or ":" not in line:
            continue
        key, value = line.split(":", 1)
        current[key] = value

    rows: list[dict[str, Any]] = []
    for event in events:
        summary = next(
            (value for key, value in event.items() if key.upper().startswith("SUMMARY")),
            "",
        )
        normalized = summary.lower()
        kind = "CPI" if "consumer price index" in normalized else None
        if "employment situation" in normalized:
            kind = "NFP"
        if kind is None:
            continue
        dt_pair = next(
            ((key, value) for key, value in event.items() if key.upper().startswith("DTSTART")),
            None,
        )
        if dt_pair is None:
            continue
        try:
            scheduled = _ics_datetime(*dt_pair)
        except (ValueError, ZoneInfoNotFoundError):
            continue
        if abs((scheduled - _utc(now)).total_seconds()) > 370 * 86400:
            continue
        reference = _previous_month(scheduled)
        rows.append(
            {
                "event_id": _canonical_event_id(kind, reference),
                "kind": kind,
                "publisher": "BLS",
                "official_scheduled_at_utc": _iso(scheduled),
                "source_url": _BLS_ICS_URL,
            }
        )
    return rows


def reconcile_official_schedule(
    local_rows: Iterable[Mapping[str, Any]],
    official_rows: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Annotate local hazard rows; never overwrite their trading schedule timestamp."""
    official_by_id = {str(row.get("event_id")): dict(row) for row in official_rows}
    reconciled: list[dict[str, Any]] = []
    for source in local_rows:
        row = dict(source)
        official = official_by_id.get(str(row.get("event_id")))
        if official is None:
            reconciled.append(row)
            continue
        local_time = _parse_iso(str(row.get("scheduled_at_utc")))
        official_time = _parse_iso(str(official.get("official_scheduled_at_utc")))
        row["local_scheduled_at_utc"] = _iso(local_time)
        row["official_scheduled_at_utc"] = _iso(official_time)
        row["official_schedule_source"] = "BLS_ICS"
        row["official_schedule_url"] = official.get("source_url")
        row["schedule_status"] = (
            "MATCHED"
            if abs((official_time - local_time).total_seconds()) <= 60.0
            else "SCHEDULE_MISMATCH"
        )
        reconciled.append(row)
    return reconciled


def _series_points(payload: Mapping[str, Any]) -> dict[str, list[tuple[str, float]]]:
    results = payload.get("Results") or {}
    series = results.get("series") if isinstance(results, Mapping) else None
    out: dict[str, list[tuple[str, float]]] = {}
    for item in series or []:
        if not isinstance(item, Mapping):
            continue
        series_id = str(item.get("seriesID") or "")
        points: list[tuple[str, float]] = []
        for row in item.get("data") or []:
            if not isinstance(row, Mapping):
                continue
            period = str(row.get("period") or "")
            if not period.startswith("M") or period == "M13":
                continue
            month = period[1:]
            value = _number(row.get("value"))
            year = str(row.get("year") or "")
            if value is None or len(year) != 4 or len(month) != 2:
                continue
            points.append((f"{year}-{month}", value))
        points.sort(reverse=True)
        out[series_id] = points
    return out


def _validate_bls_payload(payload: Mapping[str, Any]) -> tuple[set[str], str | None]:
    """Validate BLS' HTTP-200 application status and requested-series shape."""
    status = str(payload.get("status") or "").strip().upper()
    if status != "REQUEST_SUCCEEDED":
        raise ValueError(f"BLS_REQUEST_{status or 'STATUS_MISSING'}")
    results = payload.get("Results")
    series = results.get("series") if isinstance(results, Mapping) else None
    if not isinstance(series, list):
        raise ValueError("BLS_INVALID_RESULTS_SHAPE")
    present = {
        str(item.get("seriesID") or "")
        for item in series
        if isinstance(item, Mapping) and item.get("seriesID")
    }
    if not present.intersection(_BLS_SERIES):
        raise ValueError("BLS_EXPECTED_SERIES_MISSING")
    missing = sorted(set(_BLS_SERIES) - present)
    return present, ("BLS_PARTIAL_SERIES:" + ",".join(missing)) if missing else None


def _source_error_code(exc: Exception) -> str:
    message = str(exc).strip()
    if isinstance(exc, ValueError) and message.startswith("BLS_"):
        return message[:160]
    return type(exc).__name__


def _recent_event(kind: str, now: datetime) -> datetime | None:
    matches = [
        event.scheduled_at.astimezone(timezone.utc)
        for event in all_events()
        if event.kind.value.upper() == kind.upper() and event.scheduled_at <= now
    ]
    return max(matches) if matches else None


def _base_release(
    *, kind: str, reference_period: str, scheduled: datetime, now: datetime, source_url: str
) -> dict[str, Any]:
    return {
        "schema": "macro_release.v1",
        "event_id": _canonical_event_id(kind, reference_period),
        "kind": kind,
        "country": "US",
        "reference_period": reference_period,
        "scheduled_at_utc": _iso(scheduled),
        "released_at_utc": _iso(scheduled) if scheduled <= now else None,
        "actual": None,
        "survey_consensus": None,
        "model_nowcast": None,
        "previous_initial": None,
        "previous_revised": None,
        "unit": None,
        "importance": "HIGH",
        "actual_source": None,
        "consensus_source": None,
        "consensus_captured_at_utc": None,
        "source_url": source_url,
        "quality": "SCHEDULE_ONLY",
        "received_at_utc": _iso(now),
        "schedule_source": "LOCAL_HAZARD_CALENDAR",
        "schedule_status": "UNRECONCILED_OFFICIAL_SCHEDULE",
    }


def build_bls_release_rows(payload: Mapping[str, Any], *, now: datetime) -> list[dict[str, Any]]:
    now = _utc(now)
    points = _series_points(payload)
    cpi_event, nfp_event = _recent_event("CPI", now), _recent_event("NFP", now)
    rows: list[dict[str, Any]] = []

    headline = points.get("CUUR0000SA0") or []
    if (
        cpi_event
        and len(headline) >= 13
        and headline[12][1]
        and headline[0][0] == _previous_month(cpi_event)
    ):
        latest_period, latest_value = headline[0]
        row = _base_release(
            kind="CPI",
            reference_period=latest_period,
            scheduled=cpi_event,
            now=now,
            source_url="https://www.bls.gov/news.release/cpi.nr0.htm",
        )
        row.update(
            actual=round((latest_value / headline[12][1] - 1.0) * 100.0, 4),
            previous_initial=round((headline[1][1] / headline[13][1] - 1.0) * 100.0, 4)
            if len(headline) >= 14 and headline[13][1]
            else None,
            unit="% YoY",
            actual_source="BLS",
            quality="OFFICIAL_ONLY",
        )
        rows.append(row)

    core = points.get("CUSR0000SA0L1E") or []
    if (
        cpi_event
        and len(core) >= 2
        and core[1][1]
        and core[0][0] == _previous_month(cpi_event)
    ):
        latest_period, latest_value = core[0]
        row = _base_release(
            kind="CORE_CPI_MOM",
            reference_period=latest_period,
            scheduled=cpi_event,
            now=now,
            source_url="https://www.bls.gov/news.release/cpi.nr0.htm",
        )
        row.update(
            actual=round((latest_value / core[1][1] - 1.0) * 100.0, 4),
            unit="% MoM",
            actual_source="BLS",
            quality="OFFICIAL_ONLY",
        )
        rows.append(row)

    payroll = points.get("CES0000000001") or []
    if (
        nfp_event
        and len(payroll) >= 2
        and payroll[0][0] == _previous_month(nfp_event)
    ):
        latest_period, latest_value = payroll[0]
        row = _base_release(
            kind="NFP",
            reference_period=latest_period,
            scheduled=nfp_event,
            now=now,
            source_url="https://www.bls.gov/news.release/empsit.nr0.htm",
        )
        row.update(
            actual=round(latest_value - payroll[1][1], 3),
            unit="thousand",
            actual_source="BLS",
            quality="OFFICIAL_ONLY",
        )
        rows.append(row)

    unemployment = points.get("LNS14000000") or []
    if (
        nfp_event
        and unemployment
        and unemployment[0][0] == _previous_month(nfp_event)
    ):
        period, value = unemployment[0]
        row = _base_release(
            kind="UNEMPLOYMENT",
            reference_period=period,
            scheduled=nfp_event,
            now=now,
            source_url="https://www.bls.gov/news.release/empsit.nr0.htm",
        )
        row.update(actual=value, unit="%", actual_source="BLS", quality="OFFICIAL_ONLY")
        rows.append(row)

    earnings = points.get("CES0500000003") or []
    if (
        nfp_event
        and len(earnings) >= 2
        and earnings[1][1]
        and earnings[0][0] == _previous_month(nfp_event)
    ):
        period, value = earnings[0]
        row = _base_release(
            kind="AVERAGE_HOURLY_EARNINGS_MOM",
            reference_period=period,
            scheduled=nfp_event,
            now=now,
            source_url="https://www.bls.gov/news.release/empsit.nr0.htm",
        )
        row.update(
            actual=round((value / earnings[1][1] - 1.0) * 100.0, 4),
            unit="% MoM",
            actual_source="BLS",
            quality="OFFICIAL_ONLY",
        )
        rows.append(row)
    return rows


def _supplemental_rows(payload: Any, *, now: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not isinstance(payload, list):
        return rows
    for item in payload:
        if not isinstance(item, Mapping):
            continue
        country = str(item.get("country") or "").upper()
        if country not in {"USD", "US", "UNITED STATES"}:
            continue
        title = str(item.get("title") or "").lower()
        kind = "CPI" if "cpi" in title and "core" not in title else None
        if "nonfarm" in title or "non-farm" in title:
            kind = "NFP"
        if kind is None:
            continue
        date_raw = item.get("date")
        try:
            scheduled = _parse_iso(str(date_raw))
        except (TypeError, ValueError):
            continue
        reference = _previous_month(scheduled)
        rows.append(
            {
                "event_id": _canonical_event_id(kind, reference),
                "survey_consensus": _number(item.get("forecast")),
                "previous_initial": _number(item.get("previous")),
                "consensus_source": "FAIRECONOMY_WEEKLY_EXPORT",
                "consensus_captured_at_utc": _iso(now),
                "scheduled_at_utc": _iso(scheduled),
            }
        )
    return rows


def _schedule_rows(now: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in all_events():
        scheduled = event.scheduled_at.astimezone(timezone.utc)
        if abs((scheduled - now).days) > 62:
            continue
        kind = event.kind.value.upper()
        reference = scheduled.date().isoformat() if kind == "FOMC" else (
            _previous_month(scheduled)
        )
        url = (
            "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
            if kind == "FOMC"
            else "https://www.bls.gov/schedule/news_release/"
        )
        rows.append(
            _base_release(
                kind=kind,
                reference_period=reference,
                scheduled=scheduled,
                now=now,
                source_url=url,
            )
        )
    return rows


def collect_macro_releases(
    *,
    now: datetime | None = None,
    fetch_json: Callable[[str, Mapping[str, Any] | None], tuple[Any, bytes]] | None = None,
    fetch_bytes: Callable[[str], bytes] | None = None,
    include_official_schedule: bool = True,
    skip_sources: frozenset[str] = frozenset(),
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    moment = _utc(now or datetime.now(timezone.utc))
    fetcher = fetch_json or (lambda url, payload=None: _fetch_json(url, payload))
    byte_fetcher = fetch_bytes or _fetch_bytes
    official = _schedule_rows(moment)
    health: dict[str, dict[str, Any]] = {}

    official_schedule: list[dict[str, Any]] = []
    if include_official_schedule and "BLS_SCHEDULE" not in skip_sources:
        try:
            official_schedule = build_bls_schedule_rows(
                byte_fetcher(_BLS_ICS_URL), now=moment
            )
            health["BLS_SCHEDULE"] = {
                "status": "OK" if official_schedule else "STALE",
                "row_count": len(official_schedule),
                "error_code": None if official_schedule else "BLS_SCHEDULE_NO_RELEVANT_EVENTS",
            }
        except urllib.error.HTTPError as exc:
            health["BLS_SCHEDULE"] = {
                "status": "RATE_LIMITED" if exc.code == 429 else "ERROR",
                "row_count": 0,
                "error_code": f"HTTP_{exc.code}",
                "next_retry_at": _retry_after(exc, moment),
            }
        except Exception as exc:  # noqa: BLE001
            health["BLS_SCHEDULE"] = {
                "status": "ERROR",
                "row_count": 0,
                "error_code": type(exc).__name__,
            }

    if "BLS" not in skip_sources:
        try:
            bls_payload, _raw = fetcher(
                _BLS_URL,
                {"seriesid": list(_BLS_SERIES), "startyear": str(moment.year - 1), "endyear": str(moment.year)},
            )
            if not isinstance(bls_payload, Mapping):
                raise ValueError("BLS response is not an object")
            _present_series, shape_warning = _validate_bls_payload(bls_payload)
            bls_rows = build_bls_release_rows(bls_payload, now=moment)
            official.extend(bls_rows)
            health["BLS"] = {
                "status": "OK" if bls_rows and shape_warning is None else "STALE",
                "row_count": len(bls_rows),
                "error_code": shape_warning or (
                    None if bls_rows else "BLS_NO_CURRENT_RELEASE"
                ),
            }
        except urllib.error.HTTPError as exc:
            status = "RATE_LIMITED" if exc.code == 429 else "ERROR"
            health["BLS"] = {
                "status": status,
                "row_count": 0,
                "error_code": f"HTTP_{exc.code}",
                "next_retry_at": _retry_after(exc, moment),
            }
        except Exception as exc:  # noqa: BLE001 — source failure is isolated and receipted
            health["BLS"] = {
                "status": "ERROR",
                "row_count": 0,
                "error_code": _source_error_code(exc),
            }

    supplemental: list[dict[str, Any]] = []
    if "FAIRECONOMY" not in skip_sources:
        try:
            supplemental_payload, _raw = fetcher(_SUPPLEMENTAL_URL, None)
            supplemental = _supplemental_rows(supplemental_payload, now=moment)
            health["FAIRECONOMY"] = {
                "status": "OK",
                "row_count": len(supplemental),
                "error_code": None,
            }
        except urllib.error.HTTPError as exc:
            health["FAIRECONOMY"] = {
                "status": "RATE_LIMITED" if exc.code == 429 else "ERROR",
                "row_count": 0,
                "error_code": f"HTTP_{exc.code}",
                "next_retry_at": _retry_after(exc, moment),
            }
        except Exception as exc:  # noqa: BLE001
            health["FAIRECONOMY"] = {
                "status": "ERROR",
                "row_count": 0,
                "error_code": type(exc).__name__,
            }

    by_id: dict[str, dict[str, Any]] = {}
    for row in official:
        current = by_id.get(str(row["event_id"]))
        if current is None or (current.get("actual") is None and row.get("actual") is not None):
            by_id[str(row["event_id"])] = dict(row)
    by_id = {
        str(row["event_id"]): row
        for row in reconcile_official_schedule(by_id.values(), official_schedule)
    }
    supplemental_by_id = {str(row["event_id"]): row for row in supplemental}
    merged: list[dict[str, Any]] = []
    for event_id, row in by_id.items():
        extra = supplemental_by_id.get(event_id)
        release_time = row.get("released_at_utc") or row.get("scheduled_at_utc")
        merged.extend(
            merge_release_rows([row], [extra] if extra else [], release_time=str(release_time))
        )
    return sorted(merged, key=lambda row: (str(row.get("scheduled_at_utc") or ""), row["event_id"])), health


def run_collection_cycle(
    data_dir: Path,
    *,
    now: datetime | None = None,
    fetch_json=None,
    fetch_bytes=None,
) -> dict[str, Any]:
    moment = _utc(now or datetime.now(timezone.utc))
    store = BriefingObservationStore(data_dir / "macro_releases.sqlite3")
    existing_health = store.source_health()
    skip_sources: set[str] = set()
    for source_health in existing_health:
        retry_at = source_health.get("next_retry_at")
        if not retry_at:
            continue
        try:
            if _parse_iso(str(retry_at)) > moment:
                skip_sources.add(str(source_health.get("source") or ""))
        except ValueError:
            continue
    if fetch_bytes is not None:
        include_official_schedule = True
    else:
        schedule_health = next(
            (
                row
                for row in existing_health
                if row.get("source") == "BLS_SCHEDULE"
            ),
            None,
        )
        last_attempt = None
        if schedule_health and schedule_health.get("last_attempt_at"):
            try:
                last_attempt = _parse_iso(str(schedule_health["last_attempt_at"]))
            except ValueError:
                last_attempt = None
        include_official_schedule = bool(
            last_attempt is None
            or (moment - last_attempt).total_seconds() >= 24 * 3600
        )
    rows, health = collect_macro_releases(
        now=moment,
        fetch_json=fetch_json,
        fetch_bytes=fetch_bytes,
        include_official_schedule=include_official_schedule,
        skip_sources=frozenset(skip_sources),
    )
    previous_by_id = {
        str(row.get("event_id")): row for row in store.latest_macro(as_of=moment)
    }
    for row in rows:
        prior = previous_by_id.get(str(row.get("event_id")))
        # An actual fetched after release must retain the last forecast that was genuinely
        # observed before release.  A fresh post-release weekly export is never substituted.
        if (
            prior
            and row.get("survey_consensus") is None
            and prior.get("survey_consensus") is not None
        ):
            row["survey_consensus"] = prior.get("survey_consensus")
            row["consensus_source"] = prior.get("consensus_source")
            row["consensus_captured_at_utc"] = prior.get(
                "consensus_captured_at_utc"
            )
            if row.get("actual") is not None:
                row["quality"] = "OFFICIAL_ACTUAL_SUPPLEMENTAL_CONSENSUS"
        if prior:
            # A source outage or Retry-After skip must not let a newer local schedule-only
            # snapshot erase an already observed official release.  Carry immutable factual
            # fields forward while recording the current source-health failure separately.
            if row.get("actual") is None and prior.get("actual") is not None:
                for key in (
                    "released_at_utc",
                    "actual",
                    "model_nowcast",
                    "previous_initial",
                    "previous_revised",
                    "unit",
                    "actual_source",
                    "source_url",
                    "components",
                    "reactions",
                    "reaction_quality",
                    "confirmed_direction",
                    "counter_case",
                    "invalidates_at",
                    "transmission",
                ):
                    if prior.get(key) is not None:
                        row[key] = prior[key]
            for key in (
                "local_scheduled_at_utc",
                "official_scheduled_at_utc",
                "official_schedule_source",
                "official_schedule_url",
                "schedule_status",
            ):
                if row.get(key) is None and prior.get(key) is not None:
                    row[key] = prior[key]
            if row.get("actual") is not None:
                row["quality"] = (
                    "OFFICIAL_ACTUAL_SUPPLEMENTAL_CONSENSUS"
                    if row.get("survey_consensus") is not None
                    else str(prior.get("quality") or "OFFICIAL_ONLY")
                )
    inserted = 0
    row_errors = 0
    for row in rows:
        try:
            inserted += int(store.capture_macro(row))
        except ValueError:
            row_errors += 1
    for source, receipt in health.items():
        ok = receipt["status"] == "OK"
        store.record_source_health(
            source=source,
            status=receipt["status"],
            last_attempt_at=_iso(moment),
            last_success_at=_iso(moment) if ok else None,
            row_count=int(receipt["row_count"]),
            error_code=receipt.get("error_code"),
            next_retry_at=receipt.get("next_retry_at"),
        )
    store.record_source_health(
        source="LOCAL_HAZARD_CALENDAR",
        status="OK",
        last_attempt_at=_iso(moment),
        last_success_at=_iso(moment),
        row_count=sum(1 for row in rows if row.get("schedule_source") == "LOCAL_HAZARD_CALENDAR"),
        error_code=None if row_errors == 0 else "ROW_VALIDATION_ERROR",
        next_retry_at=None,
    )
    return {
        "rows": len(rows),
        "inserted": inserted,
        "row_errors": row_errors,
        "sources": health,
        "skipped_sources": sorted(skip_sources),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(PROJECT_ROOT / "data" / "auto_trade_runtime"))
    args = parser.parse_args(argv)
    result = run_collection_cycle(Path(args.data_dir))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    usable = any(receipt.get("status") == "OK" for receipt in result["sources"].values())
    return 0 if usable else 1


if __name__ == "__main__":
    raise SystemExit(main())
