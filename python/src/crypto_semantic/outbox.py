"""Durable §19 classification outbox writer (STRATEGY §19 "기록"; PLAN I38-d; read by `crypto-runtime`'s
`replay::context::text_ctx`). Append-only: existing rows are never edited or removed, only appended (the file is
rewritten atomically each time via `crypto_etl.macro_calendar.write_canonical_json`, the same convention as the
macro artifacts — the outbox is expected to stay small, sparse text events, not a per-tick stream).

Row shape (`OutboxRowDoc` on the Rust side): ``{"instrument_ids": [...], "envelope": ClassificationEnvelopeV1}``.
``instrument_ids`` is carried beside the envelope because a FALLBACK envelope's `classification` is `null` (no
`affected` list to recover the input manifest from).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from crypto_etl.macro_calendar import write_canonical_json

ARTIFACT_DIR = "text"
ARTIFACT_NAME = "classification_outbox.v1.json"
SCHEMA = "crypto.v3.classification_outbox.v1"

#: `# unverified initial` — how long a VALID classification stays an active `EVENT_IMPACT` candidate after
#: `generated_at` (STRATEGY §19 어디에도 아직 값이 없음; conservative default mirroring the macro surprise
#: post-release horizon design, PLAN I38-f).
VALID_TTL_US = 24 * 3_600_000_000


def rate_e8(value: float) -> int:
    """Float in [0, 1] -> the `Rate` e8 integer the Rust side deserializes (transparent i64, not a float)."""
    return round(value * 100_000_000)


def compute_input_hash(source_id: str, event_id: str, text: str) -> str:
    return hashlib.sha256(f"{source_id}|{event_id}|{text}".encode("utf-8")).hexdigest()


def build_valid_envelope(
    *,
    classification: dict[str, Any],
    model: str,
    prompt_version: str,
    input_hash: str,
    generated_at_us: int,
) -> dict[str, Any]:
    return {
        "classification": {
            "evidence_quotes": classification["evidence_quotes"],
            "reasoning": classification["reasoning"],
            "event_kind": classification["event_kind"],
            "direction": classification["direction"],
            "magnitude": classification["magnitude"],
            "risk": classification["risk"],
            "horizon": classification["horizon"],
            "affected": classification["affected"],
            "confidence": rate_e8(classification["confidence"]),
            "policy_tone": classification["policy_tone"],
        },
        "validation_status": "VALID",
        "fallback_reason": None,
        "model": model,
        "prompt_version": prompt_version,
        "input_hash": input_hash,
        "generated_at": generated_at_us,
        "available_at": generated_at_us,
        "expires_at": generated_at_us + VALID_TTL_US,
    }


def build_fallback_envelope(
    *,
    reason: str,
    model: str,
    prompt_version: str,
    input_hash: str,
    generated_at_us: int,
) -> dict[str, Any]:
    return {
        "classification": None,
        "validation_status": "FALLBACK",
        "fallback_reason": reason,
        "model": model,
        "prompt_version": prompt_version,
        "input_hash": input_hash,
        "generated_at": generated_at_us,
        "available_at": generated_at_us,
        "expires_at": generated_at_us,
    }


def read_outbox(lake_root: Path) -> dict[str, Any]:
    path = lake_root / ARTIFACT_DIR / ARTIFACT_NAME
    if not path.exists():
        return {"schema": SCHEMA, "rows": []}
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def append_row(lake_root: Path, instrument_ids: list[str], envelope: dict[str, Any]) -> tuple[Path, str]:
    document = read_outbox(lake_root)
    if document.get("schema") != SCHEMA:
        raise ValueError(f"classification_outbox.v1.json schema {document.get('schema')!r}")
    document["rows"].append({"instrument_ids": instrument_ids, "envelope": envelope})
    document["rows"].sort(key=lambda row: row["envelope"]["available_at"])
    return write_canonical_json(lake_root / ARTIFACT_DIR / ARTIFACT_NAME, document)


__all__ = [
    "ARTIFACT_DIR",
    "ARTIFACT_NAME",
    "SCHEMA",
    "VALID_TTL_US",
    "append_row",
    "build_fallback_envelope",
    "build_valid_envelope",
    "compute_input_hash",
    "rate_e8",
    "read_outbox",
]
