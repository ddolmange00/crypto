"""Isolated publisher boundary tests. These do not claim native Tape/cold recovery proof."""
from contextlib import closing
from decimal import Decimal
import hashlib
import importlib.util
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ops/publish_native_cold_bundle.py"
sys.path.insert(0, str(SCRIPT.parent))
SPEC = importlib.util.spec_from_file_location("native_cold_bundle_publisher", SCRIPT)
publisher = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = publisher
SPEC.loader.exec_module(publisher)


def create_closed_native_sqlite(path: Path, first_kind: str = "StateTransition", checkpoint=None) -> None:
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA auto_vacuum=NONE")
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        connection.executescript("""
            CREATE TABLE ledger_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1), format TEXT NOT NULL,
                genesis_run_key TEXT NOT NULL
            ) STRICT;
            CREATE TABLE ledger (
                seq INTEGER PRIMARY KEY CHECK (seq >= 1), kind TEXT NOT NULL,
                available_at_us INTEGER NOT NULL,
                payload TEXT NOT NULL CHECK(length(CAST(payload AS BLOB)) <= 16384),
                chain_seq INTEGER NOT NULL CHECK(chain_seq >= 0),
                chain_head BLOB NOT NULL CHECK(length(chain_head) = 32)
            ) STRICT;
        """)
        for table in ("ledger", "ledger_meta"):
            for operation in ("update", "delete"):
                connection.execute(f"CREATE TRIGGER {table}_append_only_{operation} BEFORE {operation} ON {table} "
                                   "BEGIN SELECT RAISE(ABORT, 'append-only'); END")
        connection.execute("INSERT INTO ledger_meta VALUES(1,?,?)", ("crypto.v3.ledger.v1", "a" * 64))
        connection.execute("INSERT INTO ledger VALUES(1,?,1,?,1,?)", (first_kind, "{}", b"b" * 32))
        body = publisher.canonical({"chain": {"seq": 1, "head": (b"b" * 32).hex()},
                                    "state": checkpoint or {"path": "state/" + "c" * 64 + ".cpipc", "bytes": 1,
                                                             "sha256": "c" * 64}}).decode()
        connection.execute("INSERT INTO ledger VALUES(2,'Checkpoint',2,?,1,?)", (body, b"b" * 32))
        connection.commit()
    publisher.validate_standalone_sqlite(path, wal=True)


def test_sqlite_backup_preserves_original_rows_schema_and_no_sidecars(tmp_path):
    source = tmp_path / "원본 % # 공간" / "ledger.sqlite3"
    snapshot = tmp_path / "복제 % # 공간" / "ledger.sqlite3"
    create_closed_native_sqlite(source)
    before = publisher.compute_file_sha256(source, source.stat().st_size)
    publisher.sqlite_backup(source, snapshot, source.stat().st_size, wal=True)
    with closing(publisher.open_immutable_sqlite(source)) as original:
        with closing(publisher.open_immutable_sqlite(snapshot)) as copied:
            source_metadata = publisher.read_ledger(original, "a" * 64, "")
            assert publisher.read_ledger(copied, "a" * 64, "") == source_metadata
            query = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
            assert original.execute(query).fetchall() == copied.execute(query).fetchall()
    assert source_metadata["tail"]["physical_last_seq"] == 2
    assert source_metadata["tail"]["chain_ordinal"] == 1
    assert source_metadata["checkpoint"]["ledger_physical_seq"] == 2
    assert source_metadata["verification"] == "RAW_ORIGINAL_PENDING_NATIVE_VERIFICATION"
    assert publisher.compute_file_sha256(source, source.stat().st_size) == before
    for path in (source, snapshot):
        publisher.validate_standalone_sqlite(path, wal=True)
        with path.open("rb") as reader:
            assert reader.read(20)[18:20] == b"\2\2"
        assert all(not Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))


def test_sqlite_backup_refuses_sidecar_and_original_byte_ceiling(tmp_path):
    source, snapshot = tmp_path / "source" / "ledger.sqlite3", tmp_path / "copy" / "ledger.sqlite3"
    create_closed_native_sqlite(source)
    size = source.stat().st_size
    with pytest.raises(publisher.PublicationError, match="owner byte bound"):
        publisher.sqlite_backup(source, snapshot, size - 1, wal=True)
    sidecar = Path(str(source) + "-wal")
    sidecar.write_bytes(b"original fixture evidence must not be removed")
    other = tmp_path / "other" / "ledger.sqlite3"
    with pytest.raises(publisher.PublicationError, match="sidecar"):
        publisher.sqlite_backup(source, other, size, wal=True)
    assert sidecar.read_bytes() == b"original fixture evidence must not be removed"
    assert not other.exists()
    assert not (tmp_path / "_cold_replica.json").exists()


def test_copy_changed_source_and_extra_inventory_never_seal_receipt(tmp_path):
    source = tmp_path / "source.bin"
    source.write_bytes(b"old-original")
    sha, size = publisher.compute_file_sha256(source, 100)
    entry = publisher.SourceFile("source.bin", "b", sha, size)
    source.write_bytes(b"new-original")
    destination = tmp_path / "changed-copy" / "kernel" / "source.bin"
    with pytest.raises(publisher.PublicationError, match="changed during copy"):
        publisher.copy_original_file(source, destination, entry)
    assert source.read_bytes() == b"new-original"
    assert not (tmp_path / "changed-copy" / "_cold_replica.json").exists()
    root = tmp_path / "replica"
    target = root / "kernel" / "source.bin"
    current_sha, current_bytes = publisher.compute_file_sha256(source, 100)
    current = publisher.SourceFile("source.bin", "b", current_sha, current_bytes)
    publisher.copy_original_file(source, target, current)
    rows = [{"root": 0, "path": "source.bin", "bytes": current_bytes, "sha256": current_sha}]
    publisher.validate_output_inventory(root, rows)
    (root / "extra.bin").write_bytes(b"unreceipted")
    with pytest.raises(publisher.PublicationError, match="unexpected"):
        publisher.validate_output_inventory(root, rows)
    assert (root / "extra.bin").read_bytes() == b"unreceipted"
    assert not (root / "_cold_replica.json").exists()


def test_native_artifact_pointer_remains_tagged_and_receipt_file_hash_is_plain(tmp_path):
    from native_cold_bundle.receipt_inventory import Bounds, Closure
    data = b"native artifact identity boundary fixture; decoder validation belongs to native cold-verify"
    native = hashlib.sha256(b"crypto.v3.KernelStateArtifact.v1\0" + data).hexdigest()
    plain = hashlib.sha256(data).hexdigest()
    relative = "state/" + native + ".cpipc"
    path = tmp_path / relative
    path.parent.mkdir()
    path.write_bytes(data)
    bounds = Bounds(entries=1, text=1024, file=1024, total=1024, zones={}, stores={},
                    min_free=1, multiplier=Decimal("1.5"))
    closure = Closure(tmp_path, str(tmp_path), bounds)
    pointer = {"sha256": native, "bytes": len(data), "path": relative}
    closure.add(relative, "b", expected=pointer, artifact=True)
    assert closure.files[relative].sha256 == plain
    assert closure.files[relative].sha256 != pointer["sha256"]
    assert path.read_bytes() == data
    with pytest.raises(publisher.PublicationError, match="filename differs"):
        Closure(tmp_path, str(tmp_path), bounds).add(relative, "b",
            expected={**pointer, "sha256": plain}, artifact=True)


def test_checkpoint_closure_includes_basis_and_refuses_missing_chained_or_foreign_basis(tmp_path):
    from native_cold_bundle.checkpoint_closure import add_checkpoint
    from native_cold_bundle.receipt_inventory import Bounds, Closure
    bounds = Bounds(entries=8, text=65536, file=65536, total=65536, zones={}, stores={},
                    min_free=1, multiplier=Decimal("1.5"))

    def artifact(data, directory="state"):
        digest = hashlib.sha256(b"crypto.v3.KernelStateArtifact.v1\0" + data).hexdigest()
        relative = f"{directory}/{digest}.cpipc"
        path = tmp_path / relative
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        return {"sha256": digest, "path": relative, "bytes": len(data)}

    def reused(basis):
        path = basis["path"].encode()
        return artifact(b"CV3CP002" + bytes.fromhex(basis["sha256"])
                        + basis["bytes"].to_bytes(8, "little")
                        + len(path).to_bytes(4, "little") + path + b"\0")

    def closure():
        result = Closure(tmp_path, str(tmp_path), bounds)
        result.config = {"checkpoint_directory": "state", "max_checkpoint_file_bytes": 65536}
        return result

    basis = artifact(b"CV3CP001" + b"isolated closure fixture; native decoder validates actual state")
    child = reused(basis)
    result = closure()
    add_checkpoint(result, "", child)
    assert set(result.files) == {basis["path"], child["path"]}
    add_checkpoint(result, "", child)
    assert len(result.files) == 2
    with pytest.raises(publisher.PublicationError, match="standalone"):
        add_checkpoint(closure(), "", reused(child))
    foreign = artifact(b"CV3CP001", "outside")
    with pytest.raises(publisher.PublicationError, match="outside declared"):
        add_checkpoint(closure(), "", reused(foreign))
    missing = {**basis, "path": "state/" + "a" * 64 + ".cpipc", "sha256": "a" * 64}
    with pytest.raises((publisher.PublicationError, FileNotFoundError)):
        add_checkpoint(closure(), "", reused(missing))

    # Original seed/auxiliary descriptors must close over the same basis as ledger CPs.
    from native_cold_bundle.native_closure import add_original_inputs
    genesis = {"schema": "crypto.v3.ResidentGenesis.v1", "run_key": "b" * 64}
    paths = {"genesis_path": "genesis.json", "origin_path": "original.json",
             "checkpoint_root": "", "holdout_ledger": "holdout.jsonl",
             "storage_policy": "policy.toml", "architecture": "architecture.md"}
    payloads = {"genesis.json": publisher.canonical(genesis),
                "original.json": publisher.canonical({"schema": "crypto.v3.ResidentOriginalInputs.v1",
                    "genesis": genesis, "seed": child, "auxiliary": child}),
                "holdout.jsonl": b"isolated holdout closure", "policy.toml": b"isolated policy",
                "architecture.md": b"isolated architecture"}
    for name, data in payloads.items():
        (tmp_path / name).write_bytes(data)
    bounds.stores["d"] = {"cap": {"bytes": "1MB"}}
    args = SimpleNamespace(expected_run_key="b" * 64, policy_root=str(tmp_path),
        policy="policy.toml", arch="architecture.md",
        policy_sha256=hashlib.sha256(payloads["policy.toml"]).hexdigest(),
        arch_sha256=hashlib.sha256(payloads["architecture.md"]).hexdigest())
    original_closure = closure()
    add_original_inputs(original_closure, paths, args)
    assert basis["path"] in original_closure.files and child["path"] in original_closure.files
    # A descriptor still cannot borrow a missing basis from the original namespace.
    (tmp_path / basis["path"]).rename(tmp_path / "retained-basis-fixture")
    with pytest.raises((publisher.PublicationError, FileNotFoundError)):
        add_original_inputs(closure(), paths, args)


def test_packed_checkpoint_closure_authenticates_original_bytes_and_direct_basis(tmp_path):
    from native_cold_bundle.checkpoint_closure import add_checkpoint, add_packed_catalog
    from native_cold_bundle.receipt_inventory import Bounds, Closure
    bounds = Bounds(entries=8, text=65536, file=65536, total=65536, zones={}, stores={},
                    min_free=1, multiplier=Decimal("1.5"))
    (tmp_path / "state").mkdir()

    def pointer(data):
        digest = hashlib.sha256(b"crypto.v3.KernelStateArtifact.v1\0" + data).hexdigest()
        return {"sha256": digest, "path": f"state/{digest}.cpipc", "bytes": len(data)}

    def new_closure():
        value = Closure(tmp_path, str(tmp_path), bounds)
        value.config = {"checkpoint_directory": "state", "max_checkpoint_file_bytes": 65536}
        return value

    basis_bytes = b"CV3CP001-original fixture body"
    original_bytes = basis_bytes + b"different suffix"
    basis, original = pointer(basis_bytes), pointer(original_bytes)
    (tmp_path / basis["path"]).write_bytes(basis_bytes)
    path = basis["path"].encode()
    packed = (b"CV3BP001" + bytes.fromhex(original["sha256"])
              + original["bytes"].to_bytes(8, "little") + bytes.fromhex(basis["sha256"])
              + basis["bytes"].to_bytes(8, "little") + len(path).to_bytes(4, "little") + path
              + b"\x02" + (0).to_bytes(8, "little") + len(basis_bytes).to_bytes(8, "little")
              + b"\x01" + len(b"different suffix").to_bytes(8, "little") + b"different suffix\0")
    packed_path = tmp_path / (original["path"] + ".packed")
    packed_path.write_bytes(packed)
    physical = {**pointer(packed), "path": original["path"] + ".packed"}
    receipt = {"original": original, "physical": physical, "basis": basis, "verified_at_ms": 1}
    catalog = {"schema": "crypto.v3.checkpoint_packed_catalog.v1", "receipts": [receipt]}
    catalog_path = tmp_path / "state/packed_catalog.v1.json"
    catalog_path.write_bytes(publisher.canonical(catalog))
    # All copies are inventoried even when the native reader prefers the present original.
    original_path = tmp_path / original["path"]
    original_path.write_bytes(original_bytes)
    ledger_path = tmp_path / "ledger/ledger.sqlite3"
    create_closed_native_sqlite(ledger_path, checkpoint=original)
    present = new_closure()
    with closing(publisher.open_immutable_sqlite(ledger_path)) as connection:
        publisher.read_ledger(connection, "a" * 64, "", present, "ledger/ledger.sqlite3")
    assert set(present.files) == {original["path"], physical["path"], basis["path"],
                                  "state/packed_catalog.v1.json"}
    assert present.files[physical["path"]].sha256 == hashlib.sha256(packed).hexdigest()
    assert present.files[physical["path"]].sha256 != physical["sha256"]
    original_path.rename(tmp_path / "retired-original-fixture")
    retired = new_closure()
    with closing(publisher.open_immutable_sqlite(ledger_path)) as connection:
        publisher.read_ledger(connection, "a" * 64, "", retired, "ledger/ledger.sqlite3")
    replica = tmp_path / "replica"
    for entry in retired.files.values():
        publisher.copy_original_file(retired.read_file(entry.relative), replica / entry.relative, entry)
    copied = Closure(replica, str(replica), bounds)
    copied.config = retired.config.copy()
    assert add_packed_catalog(copied, "") == {original["path"]: original}
    add_checkpoint(copied, "", original)
    assert copied.files == retired.files
    assert not (replica / original["path"]).exists()
    # A catalog is not enough: require both the physical header and an original ledger pointer.
    for override, reason in (({"physical": {**physical, "sha256": "f" * 64}}, "physical identity"),
                             ({"basis": original}, "identity")):
        catalog_path.write_bytes(publisher.canonical({**catalog, "receipts": [{**receipt, **override}]}))
        with pytest.raises(publisher.PublicationError, match=reason):
            add_packed_catalog(new_closure(), "")
    catalog_path.write_bytes(publisher.canonical(catalog))
    foreign_ledger = tmp_path / "foreign-ledger/ledger.sqlite3"
    create_closed_native_sqlite(foreign_ledger, checkpoint=basis)
    with closing(publisher.open_immutable_sqlite(foreign_ledger)) as connection:
        with pytest.raises(publisher.PublicationError, match="lacks original ledger pointer"):
            publisher.read_ledger(connection, "a" * 64, "", new_closure(), "foreign-ledger/ledger.sqlite3")
    closure = new_closure()
    add_checkpoint(closure, "", original)
    assert set(closure.files) == {original["path"] + ".packed", basis["path"]}
    assert not (tmp_path / original["path"]).exists()
    # A V2 original can depend on this byte-preserved V1 basis.
    path = original["path"].encode()
    child_bytes = (b"CV3CP002" + bytes.fromhex(original["sha256"])
                   + original["bytes"].to_bytes(8, "little") + len(path).to_bytes(4, "little") + path + b"\0")
    child = pointer(child_bytes)
    (tmp_path / child["path"]).write_bytes(child_bytes)
    add_checkpoint(closure, "", child)
    assert len(closure.files) == 3
    packed_path.write_bytes(packed[:-2] + b"X\0")
    with pytest.raises(publisher.PublicationError, match="byte SHA"):
        add_checkpoint(new_closure(), "", original)
    packed_path.write_bytes(packed)
    (tmp_path / basis["path"]).rename(tmp_path / "retained-fixture-basis")
    with pytest.raises(FileNotFoundError):
        add_checkpoint(new_closure(), "", original)


def test_closed_report_accepts_only_the_two_native_decision_wire_names():
    from native_cold_bundle.native_closure import validate_closed_report
    from native_cold_bundle.receipt_inventory import APPROVED_DURATION_US
    report = {"schema": "crypto.v3.resident_run.v1", "run_key": "a" * 64,
              "runtime_error": None, "phase": "CLOSED", "confirmed_phase": "DECISION",
              "committed_cuts": 1, "checkpoint_writes": 1, "stop_reason": "DurationElapsed",
              "started_at_us": 1, "ended_at_us": 1 + APPROVED_DURATION_US,
              "tape_maintenance": {"observed": True, "in_flight": False,
                                   "completion_ready": False, "error": None}}
    for phase in ("DECISION", "Decision"):
        validate_closed_report({**report, "confirmed_phase": phase}, "a" * 64)
    validate_closed_report({**report, "phase": "Closed"}, "a" * 64)
    for phase in ("ENDED", "Running", "DECISION", "FAILED"):
        with pytest.raises(publisher.PublicationError, match="normally closed"):
            validate_closed_report({**report, "phase": phase}, "a" * 64)
    for phase in ("decision", "SEED", "Seed", "FAILED"):
        with pytest.raises(publisher.PublicationError, match="normally closed"):
            validate_closed_report({**report, "confirmed_phase": phase}, "a" * 64)
    with pytest.raises(publisher.PublicationError, match="normally closed"):
        validate_closed_report({**report, "runtime_error": "original native failure"}, "a" * 64)


def create_all_sealed_file_closure(root: Path):
    from native_cold_bundle.receipt_inventory import Bounds
    active, sealed = root / "data/runtime_v3/tape", root / "data/lake/tape"
    active.mkdir(parents=True)
    sealed.mkdir(parents=True)
    lease = active / ".writer.lock"
    lease.write_bytes(b"existing closed fixture lease; no IPC files remain")
    # These file-identity fixtures test publisher closure only. They supply neither
    # real Parquet rows nor a fabricated native decoder/prefix verification result.
    parquet = sealed / "date=1970-01-01/hour=00.parquet"
    parquet.parent.mkdir()
    parquet.write_bytes(b"isolated original sealed-file identity")
    sha, size = publisher.compute_file_sha256(parquet, 65536)
    certificate = {"day": 0, "hour": 0, "first_seq": 1, "last_seq": 1, "rows": 1,
                   "sources": [{"segment": 0, "bytes": 8, "sha256": "b" * 64}],
                   "parquet_sha256": sha, "parquet_bytes": size, "logical_hash": "c" * 64}
    catalog = {"format": 1, "active_root": str(active), "sealed_root": str(sealed), "hours": [certificate]}
    catalog_path = sealed / "_catalog.json"
    catalog_path.write_bytes(publisher.canonical(catalog))
    roots = {"active_tape_origin": str(active), "sealed_tape_origin": str(sealed),
             "archive_origin": str(root / "data/archive")}
    bounds = Bounds(entries=16, text=65536, file=65536, total=65536,
                    zones={}, stores={}, min_free=1, multiplier=Decimal("1.5"))
    return active, lease, catalog, catalog_path, roots, bounds


def test_all_sealed_closure_preserves_existing_lease_and_refuses_empty_missing_or_unclosed(tmp_path):
    from native_cold_bundle.native_closure import read_tape_closure, validate_native_pins
    from native_cold_bundle.receipt_inventory import Closure
    root = tmp_path / "source"
    active, lease, catalog, catalog_path, roots, bounds = create_all_sealed_file_closure(root)
    closure = Closure(root, str(root), bounds)
    with publisher.read_shared_writer_lease(lease):
        result = read_tape_closure(closure, roots)
    assert result["active_files"] == 0 and result["certificates"] == 1
    assert result["archive_binding"] is False
    archive = root / "data/archive"
    archive.mkdir(parents=True)
    audit = archive / "retention_log.jsonl"
    audit.write_bytes(b'original audit source; verified by native audit reader')
    with pytest.raises(FileNotFoundError):
        read_tape_closure(Closure(root, str(root), bounds), roots)
    (archive / ".writer.lock").write_bytes(b"")
    with_audit = Closure(root, str(root), bounds)
    assert read_tape_closure(with_audit, roots)["archive_binding"] is False
    assert with_audit.files["data/archive/retention_log.jsonl"].sha256 == hashlib.sha256(audit.read_bytes()).hexdigest()
    assert "data/archive/.writer.lock" in with_audit.files
    assert closure.files["data/runtime_v3/tape/.writer.lock"].bytes == lease.stat().st_size
    replica = tmp_path / "replica"
    for entry in closure.files.values():
        publisher.copy_original_file(closure.read_file(entry.relative), replica / "kernel" / entry.relative, entry)
    assert (replica / "kernel/data/runtime_v3/tape/.writer.lock").read_bytes() == lease.read_bytes()
    assert not (replica / "kernel/data/archive").exists()
    catalog_path.write_bytes(publisher.canonical({**catalog, "hours": []}))
    with pytest.raises(publisher.PublicationError, match="closure is empty"):
        read_tape_closure(Closure(root, str(root), bounds), roots)
    absent = {**roots, "sealed_tape_origin": str(root / "missing-sealed")}
    with pytest.raises(FileNotFoundError):
        read_tape_closure(Closure(root, str(root), bounds), absent)
    day = active / "19700102"
    day.mkdir()
    (day / "00-0000.arrows").write_bytes(b"original unclosed IPC fixture")
    with pytest.raises(publisher.PublicationError, match="not normally terminated"):
        read_tape_closure(Closure(root, str(root), bounds), roots)
    pins = {"schema": "crypto.v3.native_tape_pins.v1", "status": "ORIGINAL_CLOSED_TAPE_VERIFIED",
            "repository_origin": str(root), "config_origin": "config/resident.toml", "config_sha256": "d" * 64,
            "tape_first": 1, "tape_last": 1, "physical_segments": 1, "all_segments_terminated": True,
            "ledger_snapshot_verified": False, "resident_recovery_verified": False,
            "replica_receipt_consumed": False, "tape_prefix_digest": "e" * 64}
    args = SimpleNamespace(repository_origin=str(root), config_origin="config/resident.toml")
    for override in ({"tape_last": 0}, {"physical_segments": 0}, {"all_segments_terminated": False}):
        with pytest.raises(publisher.PublicationError):
            validate_native_pins({**pins, **override}, args, "d" * 64)


def test_cold_inventory_refuses_an_acknowledged_audit_when_its_source_is_missing(tmp_path):
    from native_cold_bundle.receipt_inventory import Bounds, Closure
    source = tmp_path / "original" / "ledger.sqlite3"
    create_closed_native_sqlite(source, first_kind="RetentionApplied")
    before = source.read_bytes()
    bounds = Bounds(entries=16, text=65536, file=65536, total=65536,
                    zones={}, stores={}, min_free=1, multiplier=Decimal("1.5"))
    closure = Closure(source.parent, str(source.parent), bounds)
    closure.config = {"checkpoint_directory": "state", "max_checkpoint_file_bytes": 65536}
    closure.pins = {"archive_origin": str(source.parent / "data/archive")}
    with closing(publisher.open_immutable_sqlite(source)) as connection:
        with pytest.raises(publisher.PublicationError, match="audit source/commit fence missing"):
            publisher.read_ledger(connection, "a" * 64, "", closure, "ledger.sqlite3")
    assert source.read_bytes() == before


@pytest.mark.parametrize("kind", ("json", "toml"))
def test_independent_metadata_hash_and_parse_use_the_same_read_bytes(tmp_path, monkeypatch, kind):
    from native_cold_bundle.receipt_inventory import read_json, read_toml
    path = tmp_path / ("authority." + kind)
    trusted = b'{"max_snapshot_entries":20}' if kind == "json" else b"max_snapshot_entries = 20\n"
    changed = b'{"max_snapshot_entries":20000}' if kind == "json" else b"max_snapshot_entries = 20000\n"
    path.write_bytes(trusted)
    pin = hashlib.sha256(trusted).hexdigest()
    original_open = Path.open

    class SourceChangedAfterRead:
        def __init__(self, reader):
            self.reader = reader

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.reader.close()

        def read(self, count):
            raw = self.reader.read(count)
            self.reader.close()
            with original_open(path, "wb") as writer:
                writer.write(changed)
            return raw

    def read_with_source_change(current, mode="r", *args, **kwargs):
        reader = original_open(current, mode, *args, **kwargs)
        return SourceChangedAfterRead(reader) if current == path and mode == "rb" else reader

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", read_with_source_change)
        read = read_json if kind == "json" else read_toml
        assert read(path, 1024, pin)["max_snapshot_entries"] == 20
    assert path.read_bytes() == changed
    with pytest.raises(publisher.PublicationError, match="pinned metadata SHA differs"):
        read(path, 1024, pin)
