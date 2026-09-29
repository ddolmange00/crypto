"""Durable §19 classification outbox writer (STRATEGY §19 "기록"; PLAN I38-d; read by `crypto-runtime`'s
`replay::context::text_ctx`). Storage contract = ARCHITECTURE §3 row n / `config/v3/storage_policy.toml` store
`n`: `data/exchange_v3/semantic/outbox/<YYYY-MM>.jsonl` (UTC month of `available_at`), one canonical JSON row per
line, append-only — a row is never edited or removed, only appended as one new line (never a whole-file rewrite).
Month sealing / archiving / the Z5 cap are the storage maintenance task's job (`crypto-runtime maintain`), not this
writer's.

Row shape (`OutboxRowDoc` on the Rust side): ``{"schema": SCHEMA, "instrument_ids": [...], "envelope":
ClassificationEnvelopeV1}``. ``instrument_ids`` is carried beside the envelope because a FALLBACK envelope's
`classification` is `null` (no `affected` list to recover the input manifest from).

Concurrency: ARCHITECTURE §4-1 runs `classify` 1~2 at a time, so every append holds an OS lock on the month file
for the one-line write (released by the OS if the writer dies — no stale lockfile).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from typing import Any

SCHEMA = "crypto.v3.classification_outbox.v1"
#: Outbox directory relative to the data root (ARCHITECTURE §3 row n); the lake root is `<data root>/lake`.
OUTBOX_RELATIVE = Path("exchange_v3") / "semantic" / "outbox"
MONTH_SUFFIX = ".jsonl"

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


def month_file(outbox_dir: Path, available_at_us: int) -> Path:
    month = dt.datetime.fromtimestamp(available_at_us / 1_000_000, tz=dt.timezone.utc).strftime("%Y-%m")
    return outbox_dir / f"{month}{MONTH_SUFFIX}"


def read_rows(outbox_dir: Path) -> list[dict[str, Any]]:
    """Every row of every month file, in file-name then line order."""
    if not outbox_dir.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(outbox_dir.glob(f"*{MONTH_SUFFIX}")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("schema") != SCHEMA:
                raise ValueError(f"{path.name}:{number}: outbox schema {row.get('schema')!r}")
            rows.append(row)
    return rows


def _lock(handle: Any) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock(handle: Any) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def append_row(outbox_dir: Path, instrument_ids: list[str], envelope: dict[str, Any]) -> Path:
    """Append one row as one line to its UTC month file (module doc) and fsync it."""
    row = {"schema": SCHEMA, "instrument_ids": instrument_ids, "envelope": envelope}
    line = (json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
    path = month_file(outbox_dir, envelope["available_at"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as handle:
        _lock(handle)
        try:
            handle.seek(0, os.SEEK_END)
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            _unlock(handle)
    return path


__all__ = [
    "MONTH_SUFFIX",
    "OUTBOX_RELATIVE",
    "SCHEMA",
    "VALID_TTL_US",
    "append_row",
    "build_fallback_envelope",
    "build_valid_envelope",
    "compute_input_hash",
    "month_file",
    "rate_e8",
    "read_rows",
]
