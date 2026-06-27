"""Enriched historical market data cache for Phase 4 backtests.

The simulator reads this cache only when it already exists. Network collection
is explicit through ``scripts/collect_enriched_history.py`` so normal backtests
do not unexpectedly hit public endpoints beyond the existing candle loader.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from engine.observe.scanner.binance_live_client import BINANCE_FAPI_BASE
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical

logger = logging.getLogger(__name__)

_CACHE_DIR = PROJECT_ROOT / "data" / "backtest_enriched"
_RETRY_COUNT = 3
_RETRY_DELAY = 1.0
_HTTP_TIMEOUT = 30
_MAX_OI_LSR_DAYS = 29
_VALID_PERIODS = {"5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"}
_PERIOD_MS: dict[str, int] = {
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "6h": 21_600_000,
    "12h": 43_200_000,
    "1d": 86_400_000,
}


@dataclass(frozen=True)
class EnrichedPoint:
    timestamp: datetime
    funding_rate: Optional[float] = None
    open_interest: Optional[float] = None
    open_interest_value: Optional[float] = None
    open_interest_change_pct: Optional[float] = None
    long_short_ratio: Optional[float] = None
    long_account: Optional[float] = None
    short_account: Optional[float] = None


class EnrichedSeries:
    """Timestamp-indexed enriched points with at-or-before lookup."""

    def __init__(self, points: Iterable[EnrichedPoint]) -> None:
        self.points = sorted(points, key=lambda point: point.timestamp)
        self._timestamps = [point.timestamp for point in self.points]

    def __len__(self) -> int:
        return len(self.points)

    def at_or_before(
        self,
        timestamp: datetime,
        *,
        max_age_ms: Optional[int] = None,
    ) -> Optional[EnrichedPoint]:
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        ts = timestamp.astimezone(timezone.utc)
        idx = bisect_right(self._timestamps, ts) - 1
        if idx < 0:
            return None
        point = self.points[idx]
        if max_age_ms is not None and (ts - point.timestamp).total_seconds() * 1000 > max_age_ms:
            return None
        return point


def cache_path(symbol: str, period: str) -> Path:
    symbol = str(symbol or "").upper()
    period = _validate_period(period)
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return _CACHE_DIR / f"{symbol}_{period}.jsonl"


def period_ms(period: str) -> int:
    return _PERIOD_MS[_validate_period(period)]


def _validate_period(period: str) -> str:
    value = str(period or "").strip()
    if value not in _VALID_PERIODS:
        raise ValueError(f"Unsupported enriched data period '{period}'. Valid: {sorted(_VALID_PERIODS)}")
    return value


def _to_ms(value: datetime | int | float) -> int:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    return int(value)


def _from_ms(value: Any) -> datetime:
    return datetime.fromtimestamp(int(value) / 1000.0, tz=timezone.utc)


def _float_or_none(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _point_to_json(point: EnrichedPoint) -> dict[str, Any]:
    return {
        "t": int(point.timestamp.timestamp() * 1000),
        "funding_rate": point.funding_rate,
        "open_interest": point.open_interest,
        "open_interest_value": point.open_interest_value,
        "open_interest_change_pct": point.open_interest_change_pct,
        "long_short_ratio": point.long_short_ratio,
        "long_account": point.long_account,
        "short_account": point.short_account,
    }


def _point_from_json(obj: dict[str, Any]) -> EnrichedPoint:
    return EnrichedPoint(
        timestamp=_from_ms(obj["t"]),
        funding_rate=_float_or_none(obj.get("funding_rate")),
        open_interest=_float_or_none(obj.get("open_interest")),
        open_interest_value=_float_or_none(obj.get("open_interest_value")),
        open_interest_change_pct=_float_or_none(obj.get("open_interest_change_pct")),
        long_short_ratio=_float_or_none(obj.get("long_short_ratio")),
        long_account=_float_or_none(obj.get("long_account")),
        short_account=_float_or_none(obj.get("short_account")),
    )


def load_cached_enriched_points(
    symbol: str,
    period: str,
    *,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
) -> EnrichedSeries:
    path = cache_path(symbol, period)
    if not path.exists() or path.stat().st_size == 0:
        return EnrichedSeries(())
    points: list[EnrichedPoint] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            raw = line.strip()
            if not raw:
                continue
            try:
                point = _point_from_json(json.loads(raw))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
            t_ms = int(point.timestamp.timestamp() * 1000)
            if start_ms is not None and t_ms < int(start_ms):
                continue
            if end_ms is not None and t_ms > int(end_ms):
                continue
            points.append(point)
    return EnrichedSeries(points)


def save_enriched_points(symbol: str, period: str, points: Iterable[EnrichedPoint]) -> Path:
    path = cache_path(symbol, period)
    ordered = sorted(points, key=lambda point: point.timestamp)
    with path.open("w", encoding="utf-8") as fh:
        for point in ordered:
            fh.write(json.dumps(_point_to_json(point), ensure_ascii=False, sort_keys=True) + "\n")
    logger.info("Saved %d enriched points to %s", len(ordered), path)
    return path


def _fetch_json(path: str, params: dict[str, Any]) -> Any:
    url = f"{BINANCE_FAPI_BASE}{path}?{urllib.parse.urlencode(params)}"
    for attempt in range(1, _RETRY_COUNT + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "CryptoProject/1.0"})
            with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError) as exc:
            logger.warning(
                "Binance enriched fetch failed %s attempt %d/%d: %s",
                path,
                attempt,
                _RETRY_COUNT,
                exc,
            )
            if attempt < _RETRY_COUNT:
                time.sleep(_RETRY_DELAY)
    raise RuntimeError(f"Failed to fetch enriched history endpoint {path}")


def _fetch_windowed(
    path: str,
    *,
    symbol: str,
    period: str,
    start_ms: int,
    end_ms: int,
    limit: int,
    timestamp_key: str,
) -> list[dict[str, Any]]:
    by_ts: dict[int, dict[str, Any]] = {}
    cursor_end = int(end_ms)
    step_ms = _PERIOD_MS[period]
    while cursor_end >= start_ms:
        raw = _fetch_json(path, {
            "symbol": symbol,
            "period": period,
            "startTime": start_ms,
            "endTime": cursor_end,
            "limit": limit,
        })
        if not isinstance(raw, list) or not raw:
            break
        rows = [row for row in raw if isinstance(row, dict)]
        try:
            timestamps = [int(row[timestamp_key]) for row in rows]
        except (KeyError, TypeError, ValueError):
            break
        for row, ts_ms in zip(rows, timestamps):
            by_ts[ts_ms] = row
        first_ts = min(timestamps)
        if first_ts <= start_ms or len(rows) < limit:
            break
        next_end = first_ts - step_ms
        if next_end >= cursor_end:
            break
        cursor_end = next_end
    return [by_ts[ts] for ts in sorted(by_ts)]


def _fetch_funding_history(symbol: str, *, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = int(start_ms)
    while cursor <= end_ms:
        raw = _fetch_json("/fapi/v1/fundingRate", {
            "symbol": symbol,
            "startTime": cursor,
            "endTime": end_ms,
            "limit": 1000,
        })
        if not isinstance(raw, list) or not raw:
            break
        rows = [row for row in raw if isinstance(row, dict)]
        out.extend(rows)
        try:
            last_ts = max(int(row["fundingTime"]) for row in rows)
        except (KeyError, TypeError, ValueError):
            break
        next_cursor = last_ts + 1
        if next_cursor <= cursor or len(rows) < 1000:
            break
        cursor = next_cursor
    return out


def _funding_rate_at_or_before(
    funding_rows: list[dict[str, Any]],
    timestamp_ms: int,
) -> Optional[float]:
    last_rate: Optional[float] = None
    for row in funding_rows:
        try:
            funding_time = int(row["fundingTime"])
        except (KeyError, TypeError, ValueError):
            continue
        if funding_time > timestamp_ms:
            break
        rate = _float_or_none(row.get("fundingRate"))
        if rate is not None:
            last_rate = rate
    return last_rate


def merge_enriched_rows(
    *,
    oi_rows: Iterable[dict[str, Any]],
    lsr_rows: Iterable[dict[str, Any]],
    funding_rows: Iterable[dict[str, Any]],
) -> list[EnrichedPoint]:
    oi_by_ts: dict[int, dict[str, Any]] = {}
    for row in oi_rows:
        try:
            oi_by_ts[int(row["timestamp"])] = row
        except (KeyError, TypeError, ValueError):
            continue

    lsr_by_ts: dict[int, dict[str, Any]] = {}
    for row in lsr_rows:
        try:
            lsr_by_ts[int(row["timestamp"])] = row
        except (KeyError, TypeError, ValueError):
            continue

    funding_sorted = sorted(
        (row for row in funding_rows if isinstance(row, dict)),
        key=lambda row: int(row.get("fundingTime") or 0),
    )
    timestamps = sorted(set(oi_by_ts) | set(lsr_by_ts))
    points: list[EnrichedPoint] = []
    prev_oi: Optional[float] = None
    for ts_ms in timestamps:
        oi_row = oi_by_ts.get(ts_ms, {})
        lsr_row = lsr_by_ts.get(ts_ms, {})
        oi = _float_or_none(oi_row.get("sumOpenInterest"))
        oi_change: Optional[float] = None
        if oi is not None and prev_oi not in (None, 0.0):
            oi_change = (oi - float(prev_oi)) / float(prev_oi) * 100.0
        if oi is not None:
            prev_oi = oi
        points.append(
            EnrichedPoint(
                timestamp=_from_ms(ts_ms),
                funding_rate=_funding_rate_at_or_before(funding_sorted, ts_ms),
                open_interest=oi,
                open_interest_value=_float_or_none(oi_row.get("sumOpenInterestValue")),
                open_interest_change_pct=oi_change,
                long_short_ratio=_float_or_none(lsr_row.get("longShortRatio")),
                long_account=_float_or_none(lsr_row.get("longAccount")),
                short_account=_float_or_none(lsr_row.get("shortAccount")),
            )
        )
    return points


def collect_enriched_history(
    symbol: str,
    period: str,
    *,
    days: int = _MAX_OI_LSR_DAYS,
    end_ms: Optional[int] = None,
) -> tuple[list[EnrichedPoint], dict[str, Any]]:
    symbol = str(symbol or "").upper()
    period = _validate_period(period)
    capped_days = max(1, min(int(days), _MAX_OI_LSR_DAYS))
    end_ms = int(end_ms if end_ms is not None else time.time() * 1000)
    start_ms = end_ms - capped_days * 24 * 3600 * 1000

    oi_rows = _fetch_windowed(
        "/futures/data/openInterestHist",
        symbol=symbol,
        period=period,
        start_ms=start_ms,
        end_ms=end_ms,
        limit=500,
        timestamp_key="timestamp",
    )
    lsr_rows = _fetch_windowed(
        "/futures/data/globalLongShortAccountRatio",
        symbol=symbol,
        period=period,
        start_ms=start_ms,
        end_ms=end_ms,
        limit=500,
        timestamp_key="timestamp",
    )
    funding_rows = _fetch_funding_history(symbol, start_ms=start_ms, end_ms=end_ms)
    points = merge_enriched_rows(
        oi_rows=oi_rows,
        lsr_rows=lsr_rows,
        funding_rows=funding_rows,
    )
    meta = {
        "symbol": symbol,
        "period": period,
        "days_requested": int(days),
        "days_collected": capped_days,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "oi_rows": len(oi_rows),
        "lsr_rows": len(lsr_rows),
        "funding_rows": len(funding_rows),
        "points": len(points),
        "cache_path": str(cache_path(symbol, period)),
    }
    return points, meta


def refresh_enriched_cache(
    symbol: str,
    period: str,
    *,
    days: int = _MAX_OI_LSR_DAYS,
    end_ms: Optional[int] = None,
) -> dict[str, Any]:
    points, meta = collect_enriched_history(symbol, period, days=days, end_ms=end_ms)
    save_enriched_points(symbol, period, points)
    return meta


__all__ = [
    "EnrichedPoint",
    "EnrichedSeries",
    "cache_path",
    "collect_enriched_history",
    "load_cached_enriched_points",
    "merge_enriched_rows",
    "period_ms",
    "refresh_enriched_cache",
    "save_enriched_points",
]
