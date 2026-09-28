"""Raw text-event store (PLAN I38-d C90-20): dedupe by URL/text hash, append-only artifact `<lake-root>/text/
raw_events.v1.json` (same convention as the macro artifacts, `crypto_etl.macro_calendar.write_canonical_json`).

This module only stages text for the classifier (`crypto_semantic`); it never classifies. Every stored row also
carries the §19 classifier input's `instrument_ids` (a simple keyword tag against the five CORE symbols,
`storage/config.py` `CORE_SYMBOLS`) so a downstream `manifest` can be built without re-reading the source feed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from crypto_etl.macro_calendar import write_canonical_json
from crypto_etl.sources.text_feeds import RawTextEvent

ARTIFACT_NAME = "raw_events.v1.json"
ARTIFACT_SCHEMA = "crypto.v3.text_raw_events.v1"

#: CORE_SYMBOLS (AGENTS.md §1; `00_auto_trade/.../storage/config.py`) keyword → canonical code.
_SYMBOL_KEYWORDS: dict[str, tuple[str, ...]] = {
    "BTC": ("bitcoin", "btc"),
    "ETH": ("ethereum", "eth", "ether"),
    "SOL": ("solana", "sol"),
    "XRP": ("xrp", "ripple"),
    "BNB": ("bnb", "binance coin"),
}
_WORD_BOUNDARY = {code: re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", re.IGNORECASE) for code, words in _SYMBOL_KEYWORDS.items()}


def tag_instrument_ids(headline: str, summary: str) -> list[str]:
    """Case-insensitive whole-word match of the CORE symbol names/tickers in `headline`/`summary`; `[]` when none
    match (never a default guess, I13 "unknown을 laundering 금지" — the classifier still receives the text, but a
    FALLBACK/VALID envelope of a story matching no CORE symbol only ever produces `AlertOnly`/no evidence item)."""
    text = f"{headline} {summary}"
    return sorted(code for code, pattern in _WORD_BOUNDARY.items() if pattern.search(text))


def compute_event_id(event: RawTextEvent) -> str:
    basis = event.url or f"{event.source_id}|{event.headline}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def build_row(event: RawTextEvent, *, received_at_us: int) -> dict[str, Any]:
    published_at_us = event.published_at_us if event.published_at_us is not None else received_at_us
    return {
        "event_id": compute_event_id(event),
        "source_id": event.source_id,
        "market": event.market,
        "headline": event.headline,
        "summary": event.summary,
        "url": event.url,
        "published_at_us": published_at_us,
        "received_at_us": received_at_us,
        "instrument_ids": tag_instrument_ids(event.headline, event.summary),
    }


def read_artifact(lake_root: Path) -> dict[str, Any]:
    path = lake_root / "text" / ARTIFACT_NAME
    if not path.exists():
        return {"schema": ARTIFACT_SCHEMA, "events": []}
    return json.loads(path.read_text(encoding="utf-8"))


def append_events(lake_root: Path, events: list[RawTextEvent], *, now_us: int) -> tuple[Path, str, int]:
    """Appends new (never-seen `event_id`) rows to the artifact; `(path, sha256, new_count)`."""
    document = read_artifact(lake_root)
    if document.get("schema") != ARTIFACT_SCHEMA:
        raise ValueError(f"raw_events.v1.json schema {document.get('schema')!r}")
    seen = {row["event_id"] for row in document["events"]}
    new_count = 0
    for event in events:
        row = build_row(event, received_at_us=now_us)
        if row["event_id"] in seen:
            continue
        document["events"].append(row)
        seen.add(row["event_id"])
        new_count += 1
    document["events"].sort(key=lambda row: (row["received_at_us"], row["event_id"]))
    path, sha = write_canonical_json(lake_root / "text" / ARTIFACT_NAME, document)
    return path, sha, new_count


def now_us() -> int:
    return int(dt.datetime.now(dt.timezone.utc).timestamp() * 1_000_000)


__all__ = [
    "ARTIFACT_NAME",
    "ARTIFACT_SCHEMA",
    "append_events",
    "build_row",
    "compute_event_id",
    "now_us",
    "read_artifact",
    "tag_instrument_ids",
]
