"""FX-0918-A lake fixture manifest (PLAN I21 C20-05, STRATEGY TEST-03 T100 · holdout row B06), read-only on the lake.

Pins the Binance USDⓈ-M BTC ``bars_1m`` and ``mark_1m`` lake files that hold
[2026-09-18T00:00Z, 2026-09-20T00:00Z): path, sha256 (re-hashed from disk and compared with the lake
manifest), content_hash, rows in the window and the absent minutes. The document has no clock field,
so the same lake gives the same bytes. When a ``bars_1m`` minute of the window is absent the fixture's
expectation is the T42 degradation (STRATEGY TEST-01 T42: 1m 결손 → SCOUT = 5m 사건만, CONVICTION 정상
평가) and ``expected_degradation`` = ``"T42"``; absent ``mark_1m`` minutes are recorded as counts and
ranges only. The window lies in BURNED rows (B06 in the seed ledger; readable) and ``holdout_rows`` lists the
BURNED rows that overlap it; a FINAL_LOCK window over it stops the command.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from crypto_contracts.timeutil import MINUTE_US
from crypto_etl import holdout, legacy_export
from crypto_etl.lake_locks import BURNED, load_lock_windows, select_windows, subtract_windows
from crypto_etl.lake_read import LakeReadError, SeriesFile, list_manifest_files, load_lake_manifest, read_open_times, write_json_report

FIXTURE_SCHEMA = "crypto.v3.fixture.lake_window.v1"
FIXTURE_ID = "FX-0918-A"
SYMBOL = "BTC"
VENUE = "binance_um"
STREAMS = ("bars_1m", "mark_1m")
WINDOW = (holdout.utc_us(2026, 9, 18), holdout.utc_us(2026, 9, 20))
FIXTURE_PATH = Path("tests/v3/fixtures/fx_0918_a/manifest.json")
T42_BASIS = "STRATEGY.md TEST-01 T42: 1m 결손 → SCOUT = 5m 사건만(1m SWEEP_RECLAIM 불가), CONVICTION 정상 평가"


class FixtureError(Exception):
    """The lake or ledger cannot pin the fixture; nothing is written."""


def compute_absent_ranges(minutes: np.ndarray, t0_us: int, t1_us: int) -> list[list[str]]:
    """Runs of absent minutes in ``[t0_us, t1_us)`` as ``[first absent open, end of run)`` UTC text."""
    expected = np.arange(t0_us, t1_us, MINUTE_US, dtype=np.int64)
    absent = np.setdiff1d(expected, minutes, assume_unique=True)
    runs, start = [], None
    for index, value in enumerate(absent):
        if start is None:
            start = value
        if index + 1 == absent.size or absent[index + 1] != value + MINUTE_US:
            runs.append([holdout.format_utc(int(start)), holdout.format_utc(int(value) + MINUTE_US)])
            start = None
    return runs


def build_stream_pin(files: list[SeriesFile], lake_schema_sha256: str) -> dict[str, Any]:
    """Files overlapping the window (sha256 verified from disk) with rows in window and absent minutes."""
    pinned, minutes = [], []
    for file in sorted(files, key=lambda item: item.min_open_time_us):
        if file.max_open_time_us < WINDOW[0] or file.min_open_time_us >= WINDOW[1]:
            continue
        if legacy_export.compute_file_sha256(file.path) != file.sha256:
            raise FixtureError(f"{file.path}: sha256 on disk differs from the lake manifest")
        instants = read_open_times(file)
        inside = instants[(instants >= WINDOW[0]) & (instants < WINDOW[1])]
        pinned.append({"path": file.name, "sha256": file.sha256, "content_hash": file.content_hash, "rows": file.rows, "rows_in_window": int(inside.size)})
        minutes.append(inside)
    present = np.unique(np.concatenate(minutes)) if minutes else np.zeros(0, dtype=np.int64)
    expected = (WINDOW[1] - WINDOW[0]) // MINUTE_US
    return {
        "lake_schema_sha256": lake_schema_sha256,
        "files": pinned,
        "rows_in_window": int(sum(item["rows_in_window"] for item in pinned)),
        "expected_minutes": int(expected),
        "present_minutes": int(present.size),
        "absent_minutes": int(expected - present.size),
        "absent_ranges": compute_absent_ranges(present, *WINDOW),
    }


def _relative_text(root: Path, path: Path) -> str:
    resolved, base = path.resolve(), root.resolve()
    return resolved.relative_to(base).as_posix() if resolved.is_relative_to(base) else path.as_posix()


def build_fixture_manifest(root: Path, manifest_path: Path) -> dict[str, Any]:
    windows = load_lock_windows(root)
    if subtract_windows(WINDOW[0], WINDOW[1], select_windows(windows, SYMBOL, VENUE)) != [WINDOW]:
        raise FixtureError(f"{FIXTURE_ID} window overlaps a FINAL_LOCK window of {SYMBOL}; it cannot be read")
    burned = sorted(window.row_id for window in windows if window.kind == BURNED and window.is_for(SYMBOL, VENUE) and window.t0_us < WINDOW[1] and (window.t1_us is None or WINDOW[0] < window.t1_us))
    manifest = load_lake_manifest(root, manifest_path)
    if manifest["venue"] != VENUE:
        raise FixtureError(f"{manifest_path}: venue {manifest['venue']} is not {VENUE}")
    files = list_manifest_files(root, manifest)
    streams = {}
    for stream in STREAMS:
        series = [item for item in manifest["series"] if item["symbol"] == SYMBOL and item["stream"] == stream]
        if not series:
            raise FixtureError(f"{manifest_path}: no {SYMBOL} {stream} series")
        streams[stream] = build_stream_pin([file for file in files if file.symbol == SYMBOL and file.stream == stream], series[0]["lake_schema_sha256"])
    degraded = streams["bars_1m"]["absent_minutes"] > 0
    return {
        "schema": FIXTURE_SCHEMA,
        "fixture": FIXTURE_ID,
        "holdout_rows": burned,
        "venue": VENUE,
        "symbol": SYMBOL,
        "window": {"t0_us": WINDOW[0], "t1_us": WINDOW[1], "t0": holdout.format_utc(WINDOW[0]), "t1": holdout.format_utc(WINDOW[1])},
        "lake_manifest": {
            "path": _relative_text(root, manifest_path),
            "sha256": legacy_export.compute_file_sha256(manifest_path),
            "generation": manifest["generation"],
            "seal_content_hash": manifest["seal"]["content_hash"],
        },
        "streams": streams,
        "expected_degradation": "T42" if degraded else None,
        "expected_degradation_basis": T42_BASIS if degraded else None,
    }


def _execute_fixture(args: argparse.Namespace) -> int:
    try:
        document = build_fixture_manifest(args.root, args.manifest)
    except (FixtureError, LakeReadError, holdout.HoldoutError, OSError) as error:
        sys.stderr.write(f"fixture-manifest: {error}\n")
        return 2
    out = args.out if args.out.is_absolute() else args.root / args.out
    write_json_report(out, document)
    summary = {stream: {key: pin[key] for key in ("rows_in_window", "absent_minutes")} for stream, pin in document["streams"].items()}
    sys.stdout.write(json.dumps({"out": str(out), "expected_degradation": document["expected_degradation"], **summary}, sort_keys=True) + "\n")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Adds ``fixture-manifest`` (C20-05)."""
    parser = subparsers.add_parser("fixture-manifest", help="pin the FX-0918-A BTC bars_1m + mark_1m lake files (2026-09-18~19 UTC)")
    parser.add_argument("--manifest", type=Path, required=True, help="lake manifest, e.g. data/lake/_manifests/binance_um.json")
    parser.add_argument("--out", type=Path, default=FIXTURE_PATH, help=f"fixture manifest path (default {FIXTURE_PATH.as_posix()}, relative to --root)")
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root (default: current directory)")
    parser.set_defaults(func=_execute_fixture)
