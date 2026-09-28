"""``crypto_etl text collect`` (PLAN I38-d): fetches the official RSS/Atom feeds and Finnhub crypto/general news
(`crypto_etl.sources.text_feeds`), dedupes against `<lake-root>/text/raw_events.v1.json` and appends new rows.
No classification here (`crypto_semantic classify` reads this artifact separately). `FINNHUB_API_KEY` is read
from the environment only and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from crypto_etl import text_events
from crypto_etl.sources import text_feeds


def _print(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def run_collect(args: argparse.Namespace) -> int:
    api_key = os.environ.get("FINNHUB_API_KEY")
    events, errors = text_feeds.collect_all(finnhub_api_key=api_key)
    path, sha, new_count = text_events.append_events(Path(args.lake_root), events, now_us=text_events.now_us())
    by_source: dict[str, int] = {}
    for event in events:
        by_source[event.source_id] = by_source.get(event.source_id, 0) + 1
    _print({
        "artifact": str(path),
        "sha256": sha,
        "fetched": by_source,
        "new_rows": new_count,
        "errors": errors,
        "finnhub_key_present": bool(api_key),
    })
    return 0 if not errors or new_count > 0 else 2


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("text", help="TEXT event collection (PLAN I38-d)")
    text_sub = parser.add_subparsers(dest="text_command", required=True, metavar="TEXT_COMMAND")
    collect = text_sub.add_parser("collect", help="fetch official feeds + Finnhub, append new rows")
    collect.add_argument("--lake-root", default="data/lake")
    collect.set_defaults(func=run_collect)
