"""Source-row defect registry ``config/v3/lake_source_defects.toml`` (``crypto.v3.lake.source_defects.v1``), read-only.

Contract (``bar_ohlcv.v1`` / ``mark_ohlc.v1`` row_rules): only the rows listed there are excluded at staging, so
their minute becomes an empty interval of the venue (Binance = GAP); any other violation still refuses the
job. Staging confirms that a listed row still breaks exactly the listed rule — a listed row that parses
clean, breaks another condition, or is missing from the sources of a job whose window holds it is a stale
entry and the job is refused. The file is written by the lead; nothing here writes it. Its sha256 goes into
the ``producer`` of every staging job.
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

from crypto_etl import holdout

DEFECTS_PATH = Path("config/v3/lake_source_defects.toml")
DEFECTS_SCHEMA = "crypto.v3.lake.source_defects.v1"
ACTION_EXCLUDE_ROW = "EXCLUDE_ROW"
ENTRY_KEYS = frozenset({"venue", "symbol", "stream", "open_time", "open_time_us", "rule", "observed", "evidence", "action", "recorded"})
VENUES = ("binance_um", "kraken")
STREAMS = ("bars_1m", "mark_1m")
MINUTE_US = 60_000_000


class SourceDefectError(Exception):
    """The registry is missing or malformed; staging and reports that depend on it stop."""


@dataclass(frozen=True)
class SourceDefect:
    venue: str
    symbol: str
    stream: str
    open_time_us: int
    rule: str
    action: str


@dataclass(frozen=True)
class SourceDefects:
    """The verified registry: file sha256 and its entries."""

    sha256: str
    entries: tuple[SourceDefect, ...]

    def select(self, venue: str, symbol: str, stream: str) -> dict[int, SourceDefect]:
        """Entries of one series keyed by open_time_us."""
        return {entry.open_time_us: entry for entry in self.entries if (entry.venue, entry.symbol, entry.stream) == (venue, symbol, stream)}


def _validate_entry(number: int, item: object) -> SourceDefect:
    def fail(message: str) -> SourceDefectError:
        return SourceDefectError(f"{DEFECTS_PATH} defect #{number}: {message}")

    if not isinstance(item, dict) or set(item) != ENTRY_KEYS:
        raise fail(f"keys must be exactly {sorted(ENTRY_KEYS)}")
    open_time_us = item["open_time_us"]
    if item["venue"] not in VENUES or item["symbol"] not in holdout.CORE_SYMBOLS or item["stream"] not in STREAMS:
        raise fail(f"({item['venue']!r}, {item['symbol']!r}, {item['stream']!r}) is not a lake series")
    if type(open_time_us) is not int or open_time_us % MINUTE_US or item["open_time"] != holdout.format_utc(open_time_us):
        raise fail(f"open_time_us {open_time_us!r} is not a whole minute equal to open_time {item['open_time']!r}")
    if item["action"] != ACTION_EXCLUDE_ROW:
        raise fail(f"action {item['action']!r} is not {ACTION_EXCLUDE_ROW}")
    if not all(isinstance(item[key], str) and item[key].strip() for key in ("rule", "observed", "evidence", "recorded")):
        raise fail("rule, observed, evidence and recorded must be non-empty text")
    return SourceDefect(item["venue"], item["symbol"], item["stream"], open_time_us, item["rule"], item["action"])


def load_source_defects(root: Path) -> SourceDefects:
    """The registry under ``root`` after a full check (schema, keys, series, minute, action, uniqueness)."""
    path = root / DEFECTS_PATH
    try:
        raw = path.read_bytes()
        document = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise SourceDefectError(f"{path}: {error}") from error
    if document.get("schema") != DEFECTS_SCHEMA or set(document) - {"schema", "defect"} or not isinstance(document.get("defect", []), list):
        raise SourceDefectError(f"{path}: not a {DEFECTS_SCHEMA} document (keys schema + [[defect]] only)")
    entries = tuple(_validate_entry(number, item) for number, item in enumerate(document.get("defect", []), start=1))
    keys = [(entry.venue, entry.symbol, entry.stream, entry.open_time_us) for entry in entries]
    if len(set(keys)) != len(keys):
        raise SourceDefectError(f"{path}: a (venue, symbol, stream, open_time) is listed twice")
    return SourceDefects(hashlib.sha256(raw).hexdigest(), entries)
