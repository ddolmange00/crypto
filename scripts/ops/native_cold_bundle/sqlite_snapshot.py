"""Standalone immutable original SQLite reads and consistent native ledger backup."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from .receipt_inventory import (
    Closure, EXTERNAL_PAYLOAD_BYTES, LEDGER_ROW_BYTES, LEDGER_TRIGGERS,
    canonical, digest, integer, normal_relative, origin_relative, read_canonical_physical, require,
)
from .checkpoint_closure import add_checkpoint, add_packed_catalog

def validate_standalone_sqlite(path: Path, *, wal: bool) -> None:
    require(all(not Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")),
            "standalone source/snapshot has WAL/SHM/journal sidecar")
    with path.open("rb") as reader:
        header = reader.read(20)
    require(header[:16] == b"SQLite format 3\0" and len(header) == 20,
            "invalid SQLite main-file header")
    require(header[18:20] == (b"\2\2" if wal else b"\1\1") or
            (not wal and header[18:20] == b"\2\2"), "SQLite native header mode differs")


def open_immutable_sqlite(path: Path):
    # Path.as_uri percent-encodes Unicode/spaces/%/#/? and handles Windows drive/UNC.
    return sqlite3.connect(read_canonical_physical(path).as_uri() + "?mode=ro&immutable=1", uri=True)


def read_ledger(conn, expected_run_key: str, checkpoint_root: str,
                closure: Closure | None = None, ledger_relative: str = "") -> dict:
    meta = conn.execute("SELECT id,format,genesis_run_key FROM ledger_meta LIMIT 2").fetchall()
    require(meta == [(1, "crypto.v3.ledger.v1", expected_run_key)], "original ledger genesis differs")
    require(conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 0, "native ledger auto_vacuum differs")
    for name in LEDGER_TRIGGERS:
        require(conn.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger' AND name=?",
                             (name,)).fetchone()[0] == 1, "append-only native trigger missing")
    hasher, previous, tail, latest = hashlib.sha256(), 0, None, None
    packed = add_packed_catalog(closure, checkpoint_root) if closure else {}
    matched_packed = set()
    sql = "SELECT seq,kind,available_at_us,payload,chain_seq,chain_head FROM ledger ORDER BY seq"
    for seq, kind, at, payload, ordinal, head in conn.execute(sql):
        require(seq == previous + 1 and type(head) is bytes and len(head) == 32
                and len(payload.encode("utf-8")) <= LEDGER_ROW_BYTES,
                "original ledger row continuity/type/size differs")
        previous = seq
        # Comparison digest ONLY; never a native DecisionHash or a chain-verification claim.
        encoded = canonical([seq, kind, at, payload, ordinal, head.hex()])
        hasher.update(len(encoded).to_bytes(8, "big")); hasher.update(encoded)
        body = json.loads(payload)
        if kind == "RetentionApplied" and closure:
            archive = origin_relative(closure.origin, closure.pins["archive_origin"])
            require(archive + "/retention_log.jsonl" in closure.files
                    and archive + "/.writer.lock" in closure.files,
                    "native retention audit source/commit fence missing from cold closure")
        require(isinstance(body, dict) and type(ordinal) is int and 0 <= ordinal <= seq,
                "original ledger body/chain ordinal differs")
        if "external_payload" in body:
            require(set(body) == {"external_payload"}, "malformed original external reference")
            ref = body["external_payload"]
            require(set(ref) == {"sha256", "bytes"}
                    and 0 < integer(ref["bytes"], "external bytes") <= EXTERNAL_PAYLOAD_BYTES,
                    "native external payload bound")
            if closure:
                closure.add(ledger_relative + ".blobs/" + digest(ref["sha256"]) + ".json", "a",
                            expected=ref, maximum=EXTERNAL_PAYLOAD_BYTES)
        if kind == "Checkpoint":
            require(set(body) == {"chain", "state"}
                    and body["chain"] == {"seq": ordinal, "head": head.hex()},
                    "original checkpoint chain mark differs from physical row")
            if body["state"] is not None:
                pointer = body["state"]
                require(set(pointer) == {"sha256", "path", "bytes"}, "invalid CP pointer fields")
                relative = "/".join(p for p in (checkpoint_root, normal_relative(pointer["path"])) if p)
                if closure:
                    add_checkpoint(closure, checkpoint_root, pointer)
                    if pointer["path"] in packed:
                        require(packed[pointer["path"]] == pointer,
                                "packed catalog differs from original ledger pointer")
                        matched_packed.add(pointer["path"])
                latest = {"ledger_physical_seq": seq, "available_at_us": at, "chain_ordinal": ordinal,
                          "chain_head": head.hex(), "file": pointer}
        tail = {"physical_last_seq": seq, "available_at_us": at,
                "chain_ordinal": ordinal, "chain_head": head.hex()}
    require(tail is not None and latest is not None, "genuine full CP/original ledger tail missing")
    require(matched_packed == packed.keys(), "packed catalog lacks original ledger pointer")
    return {"genesis_run_key": expected_run_key, "rows_comparison_sha256": hasher.hexdigest(),
            "tail": tail, "checkpoint": latest, "verification": "RAW_ORIGINAL_PENDING_NATIVE_VERIFICATION"}


def sqlite_backup(source: Path, destination: Path, maximum: int, *, wal: bool,
                  source_observation=None, closure: Closure | None = None) -> None:
    if source_observation is None:
        validate_standalone_sqlite(source, wal=wal)
    else:
        require(closure is not None
                and closure.read_file(source_observation.main.relative) == source,
                "SQLite backup source observation owner differs")
        source_observation.recheck(closure)
    require(not destination.exists(), "snapshot destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    reader = (source_observation.open_reader(closure) if source_observation
              else open_immutable_sqlite(source))
    with closing(reader) as original:
        with closing(sqlite3.connect(destination)) as snapshot:
            page_size = original.execute("PRAGMA page_size").fetchone()[0]
            require(original.execute("PRAGMA page_count").fetchone()[0] * page_size <= maximum
                    and source.stat().st_size <= maximum and maximum // page_size > 0,
                    "snapshot original owner byte bound")
            snapshot.execute(f"PRAGMA page_size={page_size}")
            snapshot.execute(f"PRAGMA max_page_count={maximum // page_size}")
            original.backup(snapshot)
            mode = "WAL" if wal else "DELETE"
            require(snapshot.execute(f"PRAGMA journal_mode={mode}").fetchone()[0].lower() == mode.lower(),
                    "snapshot journal mode unavailable")
            snapshot.commit()
    validate_standalone_sqlite(destination, wal=wal)
    require(destination.stat().st_size <= maximum, "snapshot exceeded original owner file bound")
    with destination.open("r+b") as reader:
        os.fsync(reader.fileno())
    if source_observation is not None:
        source_observation.recheck(closure)
