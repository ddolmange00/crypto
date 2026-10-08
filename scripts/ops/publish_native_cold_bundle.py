#!/usr/bin/env python3
"""Publish a closed native replica; native cold recovery is a separate read-only check.

Only explicit closure files are copied. SQLite uses Connection.backup, never a DB
file copy. Output grants no retirement, authority, runnable owner or fresh fallback.
An independently SHA-pinned native cold-source-pins report supplies Tape EOF proof.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

from native_cold_bundle.receipt_inventory import (
    Closure, PublicationError, SourceFile, byte_size, canonical, compute_file_sha256,
    copy_original_file, origin_relative, preflight_destination, read_authority,
    read_shared_writer_lease, require, validate_output_inventory, write_new_json,
)
from native_cold_bundle.sqlite_snapshot import (
    open_immutable_sqlite, read_ledger, sqlite_backup, validate_standalone_sqlite,
)
from native_cold_bundle.sqlite_source import add_sqlite_source
from native_cold_bundle.native_closure import (
    add_original_inputs, read_closure, read_tape_closure, validate_pinned_source_files,
    validate_closed_ledger,
)


def build_receipt(args, closure: Closure, files: list[dict]) -> tuple[dict, int, int]:
    receipt = {"format": "crypto.v3.cold_replica.v1",
               "roots": [{"origin_root": args.repository_origin, "replica_path": "kernel"}], "files": files}
    raw = canonical(receipt)
    text = len(receipt["format"].encode()) + len(args.repository_origin.encode()) + len(b"kernel")
    text += sum(len(row["path"].encode()) + len(row["sha256"]) for row in files)
    total = len(raw) + sum(row["bytes"] for row in files)
    require(text <= closure.bounds.text and len(raw) <= closure.bounds.text and total <= closure.bounds.total,
            "cold receipt caller text/byte/global bound")
    return receipt, len(raw), total


def build_expected_native_report(args, closure: Closure, metadata: dict, pins: dict,
                                tape: dict, receipt: dict, destination: Path,
                                receipt_bytes: int, total: int, owners: dict, actual_owners: dict) -> dict:
    return {"schema": "crypto.v3.native_cold_publication.v1", "status": "EXPECTED_NATIVE_VERIFY_PINS",
            "replica_root": str(destination), "receipt_sha256": hashlib.sha256(canonical(receipt)).hexdigest(),
            "repository_origin": args.repository_origin, "config_origin": args.config_origin,
            "config_sha256": closure.files[args.config_origin].sha256,
            "expected_run_key": args.expected_run_key, "checkpoint": metadata["checkpoint"],
            "ledger": metadata, "tape_first": pins["tape_first"], "tape_last": pins["tape_last"],
            "tape_prefix_digest": pins["tape_prefix_digest"], "native_tape_pins_sha256": args.native_tape_pins_sha256,
            "closed_report_sha256": args.closed_report_sha256, "tape_closure": tape,
            "receipt_files": len(receipt["files"]), "receipt_bytes": receipt_bytes, "total_bytes": total,
            "selected_original_admission_group_bytes": owners,
            "selected_replica_admission_group_bytes": actual_owners,
            "writer_zone_tier_admission": "NOT_ASSESSED",
            "source_rechecked": True, "sqlite_consistent_backup": True, "native_recovery_verified": False,
            "sqlite_source_wal": [{"path": source.wal.relative, "sha256": source.wal.sha256,
                                    "bytes": source.wal.bytes}
                                  for source in closure.sqlite_sources.values() if source.wal],
            "retirement_authorized": False,
            "control_authority": {key: getattr(args, key) for key in (
                "policy_root", "policy", "arch", "budget_config", "policy_sha256", "arch_sha256", "budget_config_sha256")}}


def publish_files(args, closure: Closure, ledger_metadata: dict, pins: dict, tape: dict) -> dict:
    owners = closure.validate_owner_bytes()
    destination = preflight_destination(args, closure)
    destination.mkdir()
    files = []
    for entry in sorted(closure.files.values(), key=lambda file: file.relative):
        target = destination / "kernel" / entry.relative
        if entry.sqlite:
            cap = closure.bounds.stores[entry.role]["cap"]
            maximum = min(closure.bounds.file, byte_size(cap["bytes"])) if cap.get("bytes") else closure.bounds.file
            sqlite_backup(closure.read_file(entry.relative), target, maximum, wal=entry.role == "a",
                          source_observation=closure.sqlite_sources.get(entry.relative), closure=closure)
            if entry.role == "a":
                with closing(open_immutable_sqlite(target)) as snapshot:
                    require(read_ledger(snapshot, args.expected_run_key,
                                        origin_relative(closure.origin, closure.config["checkpoint_root"], root_allowed=True))
                            == ledger_metadata, "snapshot original rows/tail/CP differ")
        else:
            copy_original_file(closure.read_file(entry.relative), target, entry)
        sha, size = compute_file_sha256(target, closure.bounds.file)
        files.append({"root": 0, "path": entry.relative, "bytes": size, "sha256": sha})
    actual_owners = closure.validate_owner_bytes({row["path"]: row["bytes"] for row in files})
    validate_output_inventory(destination, files)
    closure.recheck()
    validate_pinned_source_files(closure, pins)
    for entry in closure.files.values():
        if entry.sqlite:
            closure.sqlite_sources[entry.relative].recheck(closure)
    receipt, receipt_bytes, total = build_receipt(args, closure, files)
    report = build_expected_native_report(args, closure, ledger_metadata, pins, tape, receipt,
                                         destination, receipt_bytes, total, owners, actual_owners)
    write_new_json(Path(args.report_output), report, closure.bounds.text)
    # Sealed LAST. No subsequent writes are made inside this exact-inventory replica.
    write_new_json(destination / "_cold_replica.json", receipt, closure.bounds.text)
    report["status"] = "PUBLISHED_PENDING_NATIVE_VERIFY"
    return report


def publish_native_cold_bundle(args) -> dict:
    resources, policy, bounds = read_authority(args)
    closure, paths, pins, closed_report = read_closure(args, resources, policy, bounds)
    with ExitStack() as leases:
        leases.enter_context(read_shared_writer_lease(closure.read_file(paths["ledger_path"] + ".lock")))
        active = origin_relative(closure.origin, pins["active_tape_origin"])
        leases.enter_context(read_shared_writer_lease(closure.read_file(active + "/.writer.lock")))
        archive = origin_relative(closure.origin, pins["archive_origin"])
        archive_lock = closure.root / archive / ".writer.lock"
        if archive_lock.exists():
            leases.enter_context(read_shared_writer_lease(closure.read_file(archive + "/.writer.lock")))
        add_original_inputs(closure, paths, args)
        tape = read_tape_closure(closure, pins)
        ledger = add_sqlite_source(closure, paths["ledger_path"], "a", wal=True)
        with closing(ledger.open_reader(closure)) as original:
            metadata = read_ledger(original, args.expected_run_key, paths["checkpoint_root"], closure, paths["ledger_path"])
        validate_closed_ledger(closed_report, metadata)
        inbox = closure.root / paths["control_inbox"]
        if inbox.exists():
            add_sqlite_source(closure, paths["control_inbox"], "e", wal=False,
                              maximum=byte_size(bounds.stores["e"]["cap"]["bytes"]))
        validate_pinned_source_files(closure, pins)
        return publish_files(args, closure, metadata, pins, tape)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-root", "repository-origin", "config-origin", "destination", "report-output",
                 "native-tape-pins", "native-tape-pins-sha256", "closed-report", "closed-report-sha256",
                 "expected-run-key", "policy-root", "policy", "policy-sha256", "arch", "arch-sha256",
                 "budget-config", "budget-config-sha256"):
        parser.add_argument("--" + name, required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        report = publish_native_cold_bundle(args)
    except (PublicationError, OSError, ValueError, KeyError, TypeError, ArithmeticError,
            RecursionError, sqlite3.Error) as error:
        print(json.dumps({"schema": "crypto.v3.native_cold_publication.v1", "status": "REFUSED_UNSEALED",
                          "error": str(error), "retirement_authorized": False}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
