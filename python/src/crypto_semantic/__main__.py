"""``python -m crypto_semantic classify --input <raw_events.v1.json> --out <outbox dir>`` (ARCHITECTURE §4-1 "LLM
분류"; outbox dir = ``data/exchange_v3/semantic/outbox``, §3 row n): classifies every raw text event not yet in
the outbox and appends the result — VALID or FALLBACK, never both, never a partial value (§19). Idempotent: a re-run skips `input_hash`es already in the outbox (replay never
re-calls the LLM, module doc of `replay::context::text_ctx`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from crypto_semantic import classify as classify_mod
from crypto_semantic import outbox


def _print(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def run_classify(args: argparse.Namespace) -> int:
    manifest = json.loads(Path(args.input).read_text(encoding="utf-8"))
    rows = manifest if isinstance(manifest, list) else manifest.get("events", [])
    outbox_dir = Path(args.out)
    known_hashes = {row["envelope"]["input_hash"] for row in outbox.read_rows(outbox_dir)}
    processed = 0
    skipped = 0
    valid = 0
    fallback = 0
    escalated = 0
    for row in rows:
        text = f"{row.get('headline', '')}. {row.get('summary', '')}".strip()
        if not text:
            continue
        input_hash = outbox.compute_input_hash(row["source_id"], row["event_id"], text)
        if input_hash in known_hashes:
            skipped += 1
            continue
        outcome = classify_mod.classify_event(
            text, row.get("instrument_ids", []), source_id=row["source_id"], event_id=row["event_id"]
        )
        outbox.append_row(outbox_dir, outcome.instrument_ids, outcome.envelope)
        known_hashes.add(input_hash)
        processed += 1
        escalated += int(outcome.escalated)
        if outcome.envelope["validation_status"] == "VALID":
            valid += 1
        else:
            fallback += 1
    _print({
        "processed": processed, "skipped_already_classified": skipped,
        "valid": valid, "fallback": fallback, "escalated_to_ollama": escalated,
    })
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("classify", help="classify raw text events into the durable outbox")
    parser.add_argument("--input", required=True, help="raw_events.v1.json (or a bare JSON array of the same rows)")
    parser.add_argument("--out", required=True, help="outbox dir, data/exchange_v3/semantic/outbox (appends to <out>/<YYYY-MM>.jsonl)")
    parser.set_defaults(func=run_classify)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crypto_semantic", description="STRATEGY §19 TEXT classification (PLAN I38-d)")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    register(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
