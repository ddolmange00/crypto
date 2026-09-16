"""Streaming inventory + quality checks for Kraken archive members.

Single read-only pass per member. Nothing is created or interpolated:
assets/periods that do not exist are reported as absent, never filled.
"""
from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .kraken_archive import ARCHIVE_PATH

MAX_STORED_GAPS = 64


@dataclass(frozen=True)
class GapRange:
    prev_ts: int
    next_ts: int
    missing_bars: int


@dataclass
class InventoryResult:
    pair: str
    tf_minutes: int
    rows: int = 0
    first_ts: int | None = None
    last_ts: int | None = None
    unique_ts: int = 0
    duplicate_ts: int = 0
    malformed_rows: int = 0
    zero_or_negative_values: int = 0
    ohlc_violations: int = 0
    out_of_order_rows: int = 0
    expected_bars: int | None = None
    missing_bars: int | None = None
    gaps: list[GapRange] = field(default_factory=list)
    gaps_truncated: bool = False
    byte_sha256: str | None = None  # SHA256 of raw member bytes (this pass)

    def finalize(self) -> "InventoryResult":
        if self.first_ts is not None and self.last_ts is not None:
            step = self.tf_minutes * 60
            self.expected_bars = (self.last_ts - self.first_ts) // step + 1
            self.missing_bars = max(0, self.expected_bars - self.unique_ts)
        return self


def parse_kraken_row(line: str) -> tuple[int, float, float, float, float, float, int]:
    """Parse 'ts,open,high,low,close,volume,trades'. Raises ValueError."""
    parts = line.strip().split(",")
    if len(parts) != 7:
        raise ValueError(f"expected 7 columns, got {len(parts)}: {line[:120]!r}")
    ts = int(float(parts[0]))
    o, h, low, c, v = (float(parts[1]), float(parts[2]), float(parts[3]),
                       float(parts[4]), float(parts[5]))
    trades = int(float(parts[6]))
    return ts, o, h, low, c, v, trades


def _assess_row(o: float, h: float, low: float, c: float, v: float) -> tuple[bool, bool]:
    """Return (has_zero_or_negative, violates_ohlc)."""
    bad_value = o <= 0 or h <= 0 or low <= 0 or c <= 0 or v < 0
    violates = h < max(o, c) or low > min(o, c) or h < low
    return bad_value, violates


def inventory_member(arcname: str, tf_minutes: int,
                     path: Path = ARCHIVE_PATH) -> InventoryResult:
    """Stream one archive member, read-only. Never extracts to disk."""
    res = InventoryResult(pair="", tf_minutes=tf_minutes)
    pair = ""
    seen: set[int] = set()
    prev_ts: int | None = None
    step = tf_minutes * 60
    with zipfile.ZipFile(path, "r") as zf:
        with zf.open(arcname, "r") as f:
            hasher = hashlib.sha256()
            for raw in f:
                hasher.update(raw)
                try:
                    line = raw.decode().strip()
                except UnicodeDecodeError:
                    res.malformed_rows += 1
                    continue
                if not line:
                    continue
                # Header row (only BTCUSD_Daily_OHLC.csv carries one) — skip.
                if res.rows == 0 and res.malformed_rows == 0 and line[:1].isalpha():
                    continue
                try:
                    ts, o, h, low, c, v, _trades = parse_kraken_row(line)
                except ValueError:
                    res.malformed_rows += 1
                    continue
                res.rows += 1
                if res.first_ts is None:
                    res.first_ts = ts
                res.last_ts = ts
                is_dup = ts in seen
                if is_dup:
                    res.duplicate_ts += 1
                else:
                    seen.add(ts)
                    res.unique_ts += 1
                if prev_ts is not None:
                    if not is_dup and ts < prev_ts:
                        res.out_of_order_rows += 1
                    if ts > prev_ts:
                        skipped = (ts - prev_ts) // step - 1
                        if skipped > 0:
                            if len(res.gaps) < MAX_STORED_GAPS:
                                res.gaps.append(GapRange(prev_ts, ts, skipped))
                            else:
                                res.gaps_truncated = True
                prev_ts = ts if (prev_ts is None or ts > prev_ts) else prev_ts
                bad_value, violates = _assess_row(o, h, low, c, v)
                if bad_value:
                    res.zero_or_negative_values += 1
                if violates:
                    res.ohlc_violations += 1
    # Recover pair label from the archive member name.
    base = arcname.rsplit("/", 1)[-1]
    if base.endswith(".csv"):
        base = base[: -len(".csv")]
    pair = base.rsplit("_", 1)[0] if "_" in base else base
    res.pair = pair
    res.byte_sha256 = hasher.hexdigest()
    return res.finalize()


def summarize(result: InventoryResult) -> dict:
    return {
        "pair": result.pair,
        "tf_minutes": result.tf_minutes,
        "rows": result.rows,
        "first_ts": result.first_ts,
        "last_ts": result.last_ts,
        "unique_ts": result.unique_ts,
        "expected_bars": result.expected_bars,
        "missing_bars": result.missing_bars,
        "duplicate_ts": result.duplicate_ts,
        "malformed_rows": result.malformed_rows,
        "zero_or_negative_values": result.zero_or_negative_values,
        "ohlc_violations": result.ohlc_violations,
        "out_of_order_rows": result.out_of_order_rows,
        "gap_ranges": len(result.gaps),
        "gaps_truncated": result.gaps_truncated,
    }
