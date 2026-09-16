"""Dataset identity: every processed dataset carries full provenance.

source/exchange/instrument/pair/timeframe/valid_from/valid_to/rows/gaps/
source_hash/transform_version/output_hash. Same source bytes + same transform
version reproduce the same output bytes (or the same canonical hash).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from .kraken_archive import EXCHANGE, INSTRUMENT, SOURCE
from .kraken_resample import TRANSFORM_VERSION


@dataclass(frozen=True)
class DatasetIdentity:
    source: str
    exchange: str
    instrument: str
    pair: str
    timeframe_minutes: int
    timeframe_kind: str  # "native" | "resampled"
    base_timeframe_minutes: int | None  # resample source; None when native
    valid_from: int
    valid_to: int
    rows: int
    gaps: int
    source_hash: str
    transform_version: str
    output_hash: str
    output_hash_scope: str = "canonical_rows"
    # "member_bytes" (native: raw member bytes) | "canonical_rows" (resampled)

    def canonical(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


def build_identity(pair: str, timeframe_minutes: int, timeframe_kind: str,
                   base_timeframe_minutes: int | None,
                   valid_from: int, valid_to: int, rows: int, gaps: int,
                   source_hash: str, output_hash: str,
                   transform_version: str = TRANSFORM_VERSION,
                   output_hash_scope: str = "canonical_rows") -> DatasetIdentity:
    return DatasetIdentity(
        source=SOURCE, exchange=EXCHANGE, instrument=INSTRUMENT, pair=pair,
        timeframe_minutes=timeframe_minutes, timeframe_kind=timeframe_kind,
        base_timeframe_minutes=base_timeframe_minutes,
        valid_from=valid_from, valid_to=valid_to, rows=rows, gaps=gaps,
        source_hash=source_hash, transform_version=transform_version,
        output_hash=output_hash, output_hash_scope=output_hash_scope)


def calculate_output_hash(rows_canonical: list[str]) -> str:
    """Hash canonical 'ts|o|h|l|c|v|trades' row strings (already ordered)."""
    h = hashlib.sha256()
    for row in rows_canonical:
        h.update((row + "\n").encode())
    return h.hexdigest()


def format_canonical_row(ts: int, o: float, h: float, low: float, c: float,
                         v: float, trades: int) -> str:
    return f"{ts}|{o!r}|{h!r}|{low!r}|{c!r}|{v!r}|{trades}"
