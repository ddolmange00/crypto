"""Archive-aware JSONL readers for data-rollup consumers.

`data_rollup.prune_raw_jsonl()` writes removed rows to
`<data>/archive/<stem>.pruned_YYYYMMDD.jsonl.gz`. Review tools that use the
full historical stream must read those archives before active-file pruning can
be enabled safely.

⚠️ **Bounded history (2026-07-13):** these gz archives are NOT retained forever.
`data_rollup.prune_old_archives()` deletes archives older than
`CRYPTO_ARCHIVE_RETAIN_DAYS` (default 56, floor 7). So the raw stream reachable
here is bounded to roughly `CRYPTO_ROLLUP_RETAIN_DAYS`(14 active) +
`CRYPTO_ARCHIVE_RETAIN_DAYS`(≈70d default) of *per-row* detail. Beyond that only
the daily rollup **summaries** (`rollups/YYYY-MM-DD.json` — per-engine count /
mean_conviction / net-R buckets) survive, NOT per-row fields (decision_id,
per-row conviction, bases). A consumer needing per-decision history longer than
that window must run before deletion or raise the retention env.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Sequence


@dataclass(frozen=True)
class JsonlLoadResult:
    records: List[Dict[str, Any]]
    issues: List[Dict[str, Any]]


def archive_paths_for(active_path: Path, *, archive_dir: Path | None = None) -> List[Path]:
    archive_root = archive_dir or (active_path.parent / "archive")
    if not archive_root.exists():
        return []
    return sorted(archive_root.glob(f"{active_path.stem}.pruned_*.jsonl.gz"))


def _read_one(path: Path) -> JsonlLoadResult:
    records: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rt", encoding="utf-8") as fh:
            for line_no, raw in enumerate(fh, start=1):
                if not raw.strip():
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError as exc:
                    issues.append({
                        "path": str(path),
                        "line": line_no,
                        "issue": "malformed_json",
                        "kind": "malformed_json",
                        "detail": str(exc),
                    })
                    continue
                if not isinstance(payload, dict):
                    issues.append({
                        "path": str(path),
                        "line": line_no,
                        "issue": "non_object_record",
                        "kind": "non_object_record",
                    })
                    continue
                records.append(payload)
    except OSError as exc:
        issues.append({
            "path": str(path),
            "line": 0,
            "issue": "read_error",
            "kind": "read_error",
            "detail": str(exc),
        })
    return JsonlLoadResult(records, issues)


def load_jsonl_with_archives(active_path: Path, *, include_archives: bool = True) -> JsonlLoadResult:
    archives = archive_paths_for(active_path) if include_archives else []
    paths: Sequence[Path] = [*archives, active_path]
    records: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    saw_existing_path = False
    archive_records: List[Dict[str, Any]] = []
    active_records: List[Dict[str, Any]] = []
    for path in paths:
        if not path.exists():
            continue
        saw_existing_path = True
        loaded = _read_one(path)
        if path == active_path:
            active_records.extend(loaded.records)
        else:
            archive_records.extend(loaded.records)
        issues.extend(loaded.issues)
    if not saw_existing_path:
        issues.append({
            "path": str(active_path),
            "line": 0,
            "issue": "missing_file",
            "kind": "missing_file",
        })
        return JsonlLoadResult(records, issues)

    active_keys = {
        json.dumps(record, sort_keys=True, ensure_ascii=False, default=str)
        for record in active_records
    }
    records.extend(
        record for record in archive_records
        if json.dumps(record, sort_keys=True, ensure_ascii=False, default=str) not in active_keys
    )
    records.extend(active_records)
    return JsonlLoadResult(records, issues)


__all__ = ("JsonlLoadResult", "archive_paths_for", "load_jsonl_with_archives")
