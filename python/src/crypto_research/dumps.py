"""Readers of the ``crypto-runtime`` research dumps (PLAN I23 C30-04 · C30-08 · C30-09): ``bars dump`` · ``map dump``.

Contract (worker W2-A, 2026-09-25), one JSON object per line:

- ``crypto.v3.bars_dump.v1``: venue, symbol, tf, open_time_us, close_time_us, status ``FINALIZED | GAPPED``
  (``PROVISIONAL`` also accepted: a member of the W2-A ``BarStatus`` enum, never compared), open_e8 … close_e8 (null
  allowed unless FINALIZED), volume_e8 = decimal string of the i128 e8 (same), present_minutes, expected_minutes,
  revision; error lines ``crypto.v3.bars_dump.error.v1`` (unread span: t0_us, t1_us, kind, error — the W2-A writer,
  2026-09-25); last line ``crypto.v3.bars_dump.summary.v1``.
- ``crypto.v3.map_dump.v1``: venue, symbol, stf, t_us, close_e8 | null (GAPPED or missing sTF bar), a_s_f64 (price
  units, the sTF Wilder ATR) | null,
  views ``[{level_id, sub_index, lo_e8, hi_e8, mid_e8, grade MAJOR|MINOR, blocking, relative_position
  ABOVE|INSIDE|BELOW}]``, active_below · active_above = view index | null, error = null | text; with ``--members`` also
  ``members[{source, kind, tf, anchor_e8, formed_at_us, available_at_us, level_id}]``; last line
  ``crypto.v3.map_dump.summary.v1``.

A line whose ``error`` is set is data: it is returned (never dropped) with only the fields it carries, and the callers
count it (FINAL_LOCK windows arrive this way). Any other schema, a missing key or a wrong type on a data line stops the
reader with :class:`DumpError`: the contract is not guessed around.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BARS_SCHEMA = "crypto.v3.bars_dump.v1"
BARS_ERROR_SCHEMA = "crypto.v3.bars_dump.error.v1"
BARS_SUMMARY_SCHEMA = "crypto.v3.bars_dump.summary.v1"
MAP_SCHEMA = "crypto.v3.map_dump.v1"
MAP_SUMMARY_SCHEMA = "crypto.v3.map_dump.summary.v1"
BAR_STATUSES = frozenset({"FINALIZED", "GAPPED", "PROVISIONAL"})
GRADES = frozenset({"MAJOR", "MINOR"})
POSITIONS = frozenset({"ABOVE", "INSIDE", "BELOW"})
SOURCES = frozenset({"SWING_PIVOT", "PERIOD_HIGH", "PERIOD_LOW", "PERIOD_CLOSE", "VOLUME_HVN", "VOLUME_POC", "NAKED_POC"})
KINDS = frozenset({"HIGH", "LOW", "CENTER"})


class DumpError(Exception):
    """A dump line breaks the contract (module docs); the report is not produced."""


@dataclass(frozen=True)
class DumpBar:
    venue: str
    symbol: str
    tf: str
    open_time_us: int
    close_time_us: int
    status: str
    open_e8: int | None
    high_e8: int | None
    low_e8: int | None
    close_e8: int | None
    volume_e8: int | None
    present_minutes: int
    expected_minutes: int
    revision: int


@dataclass(frozen=True)
class MapView:
    level_id: str
    sub_index: int
    lo_e8: int
    hi_e8: int
    mid_e8: int
    grade: str
    blocking: bool
    relative_position: str


@dataclass(frozen=True)
class MapMember:
    source: str
    kind: str
    tf: str
    anchor_e8: int
    formed_at_us: int
    available_at_us: int
    level_id: str


@dataclass(frozen=True)
class MapLine:
    """One sTF close. ``error`` set → the other fields may be absent (views empty, a_s None)."""

    venue: str
    symbol: str
    stf: str
    t_us: int
    close_e8: int | None
    a_s: float | None
    views: tuple[MapView, ...]
    active_below: int | None
    active_above: int | None
    members: tuple[MapMember, ...] | None
    error: str | None


def _read_field(obj: dict[str, Any], key: str, kind: type | tuple[type, ...], where: str, nullable: bool = False) -> Any:
    if key not in obj:
        raise DumpError(f"{where}: missing `{key}`")
    value = obj[key]
    if value is None and nullable:
        return None
    if isinstance(value, bool) and kind is not bool or not isinstance(value, kind):
        raise DumpError(f"{where}: `{key}` = {value!r} is not {kind}")
    return value


def _read_choice(obj: dict[str, Any], key: str, allowed: frozenset[str], where: str) -> str:
    value = _read_field(obj, key, str, where)
    if value not in allowed:
        raise DumpError(f"{where}: `{key}` = {value!r} not in {sorted(allowed)}")
    return value


def _iter_json_lines(path: Path) -> Iterator[tuple[str, dict[str, Any]]]:
    with open(path, encoding="utf-8") as source:
        for number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as error:
                raise DumpError(f"{path}:{number}: not JSON ({error})") from error
            if not isinstance(obj, dict) or not isinstance(obj.get("schema"), str):
                raise DumpError(f"{path}:{number}: not a dump object with `schema`")
            yield f"{path.name}:{number}", obj


def read_bars_dump(path: Path) -> tuple[list[DumpBar], list[dict[str, Any]], list[dict[str, Any]]]:
    """(bars, error lines, summary lines) of one ``bars dump`` file."""
    bars, errors, summaries = [], [], []
    for where, obj in _iter_json_lines(path):
        if obj["schema"] == BARS_SUMMARY_SCHEMA:
            summaries.append(obj)
        elif obj["schema"] == BARS_ERROR_SCHEMA or (obj["schema"] == BARS_SCHEMA and obj.get("error") is not None):
            errors.append({"where": where, **obj})
        elif obj["schema"] != BARS_SCHEMA:
            raise DumpError(f"{where}: schema {obj['schema']!r} is not {BARS_SCHEMA}")
        else:
            bars.append(_parse_bar(obj, where))
    return bars, errors, summaries


def _parse_bar(obj: dict[str, Any], where: str) -> DumpBar:
    status = _read_choice(obj, "status", BAR_STATUSES, where)
    open_ended = status != "FINALIZED"
    prices = [_read_field(obj, key, int, where, nullable=open_ended) for key in ("open_e8", "high_e8", "low_e8", "close_e8")]
    volume = _read_field(obj, "volume_e8", str, where, nullable=open_ended)
    if volume is not None and not volume.lstrip("-").isdigit():
        raise DumpError(f"{where}: volume_e8 {volume!r} is not a decimal integer string")
    texts = [_read_field(obj, key, str, where) for key in ("venue", "symbol", "tf")]
    times = [_read_field(obj, key, int, where) for key in ("open_time_us", "close_time_us")]
    counts = [_read_field(obj, key, int, where) for key in ("present_minutes", "expected_minutes", "revision")]
    return DumpBar(*texts, *times, status, *prices, None if volume is None else int(volume), *counts)


def iter_map_dump(path: Path) -> Iterator[MapLine | dict[str, Any]]:
    """Every close of one ``map dump`` file in file order (a summary line is yielded as its dict)."""
    for where, obj in _iter_json_lines(path):
        if obj["schema"] == MAP_SUMMARY_SCHEMA:
            yield obj
        elif obj["schema"] != MAP_SCHEMA:
            raise DumpError(f"{where}: schema {obj['schema']!r} is not {MAP_SCHEMA}")
        else:
            yield _parse_map_line(obj, where)


def _parse_map_line(obj: dict[str, Any], where: str) -> MapLine:
    head = [_read_field(obj, key, str, where) for key in ("venue", "symbol", "stf")] + [_read_field(obj, "t_us", int, where)]
    error = _read_field(obj, "error", str, where, nullable=True)
    if error is not None:
        return MapLine(*head, None, None, (), None, None, None, error)
    a_s = _read_field(obj, "a_s_f64", (int, float), where, nullable=True)
    views = tuple(_parse_view(item, f"{where} views[{index}]") for index, item in enumerate(_read_field(obj, "views", list, where)))
    active = [_read_field(obj, key, int, where, nullable=True) for key in ("active_below", "active_above")]
    if any(index is not None and not 0 <= index < len(views) for index in active):
        raise DumpError(f"{where}: active index {active} outside the {len(views)} views")
    members = None
    if "members" in obj:
        members = tuple(_parse_member(item, f"{where} members[{index}]") for index, item in enumerate(_read_field(obj, "members", list, where)))
    return MapLine(*head, _read_field(obj, "close_e8", int, where, nullable=True), None if a_s is None else float(a_s), views, *active, members, None)


def _parse_view(obj: Any, where: str) -> MapView:
    if not isinstance(obj, dict):
        raise DumpError(f"{where}: not an object")
    return MapView(
        _read_field(obj, "level_id", str, where), _read_field(obj, "sub_index", int, where), _read_field(obj, "lo_e8", int, where), _read_field(obj, "hi_e8", int, where),
        _read_field(obj, "mid_e8", int, where), _read_choice(obj, "grade", GRADES, where), _read_field(obj, "blocking", bool, where), _read_choice(obj, "relative_position", POSITIONS, where),
    )


def _parse_member(obj: Any, where: str) -> MapMember:
    if not isinstance(obj, dict):
        raise DumpError(f"{where}: not an object")
    return MapMember(
        _read_choice(obj, "source", SOURCES, where), _read_choice(obj, "kind", KINDS, where), _read_field(obj, "tf", str, where), _read_field(obj, "anchor_e8", int, where),
        _read_field(obj, "formed_at_us", int, where), _read_field(obj, "available_at_us", int, where), _read_field(obj, "level_id", str, where),
    )
