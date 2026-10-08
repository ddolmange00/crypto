"""Actual SQLite WAL backup boundary; no original checkpoint, deletion, or native restore claim."""
from contextlib import closing, contextmanager
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import sqlite3

import pytest

from test_native_cold_bundle import create_closed_native_sqlite, publisher
from native_cold_bundle.receipt_inventory import Bounds, Closure
from native_cold_bundle.sqlite_source import add_sqlite_source
from native_cold_bundle.native_closure import validate_closed_ledger


def source_closure(root: Path, *, cap="1MB", zone=1 << 20):
    bounds = Bounds(entries=16, text=65536, file=1 << 20, total=2 << 20,
                    zones={"Z5": zone}, stores={"a": {"zone": "Z5", "cap": {"bytes": cap}}},
                    min_free=1, multiplier=Decimal("1.5"))
    return Closure(root, str(root), bounds)


def append_row(writer, seq):
    writer.execute("INSERT INTO ledger VALUES(?,'StateTransition',?,'{}',?,?)",
                   (seq, seq, seq - 1, b"c" * 32))
    writer.commit()


@contextmanager
def original_wal(root: Path):
    path = root / "ledger.sqlite3"
    create_closed_native_sqlite(path)
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        append_row(writer, 3)
        yield path, writer


def test_wal_only_committed_tail_is_backed_up_without_mutating_original(tmp_path):
    with original_wal(tmp_path / "original") as (path, _):
        closure = source_closure(path.parent)
        observation = add_sqlite_source(closure, path.name, "a", wal=True)
        assert observation.wal is not None
        before = [p.read_bytes() for p in (path, Path(str(path) + "-wal"))]
        with closing(publisher.open_immutable_sqlite(path)) as stale:
            assert publisher.read_ledger(stale, "a" * 64, "")["tail"]["physical_last_seq"] == 2
        with closing(observation.open_reader(closure)) as current:
            expected = publisher.read_ledger(current, "a" * 64, "")
            assert expected["tail"]["physical_last_seq"] == 3
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                current.execute("CREATE TABLE forbidden_write (id INTEGER)")
        destination = tmp_path / "replica/ledger.sqlite3"
        publisher.sqlite_backup(path, destination, 1 << 20, wal=True,
                                source_observation=observation, closure=closure)
        with closing(publisher.open_immutable_sqlite(destination)) as copied:
            assert publisher.read_ledger(copied, "a" * 64, "") == expected
        publisher.validate_standalone_sqlite(destination, wal=True)
        assert before == [p.read_bytes() for p in (path, Path(str(path) + "-wal"))]
        closure.recheck()
        assert set(closure.files) == {path.name}  # Never overlay original WAL on a backed-up DB.
        assert closure.validate_owner_bytes()["a"] == path.stat().st_size + observation.extra_bytes
        assert closure.validate_owner_bytes({path.name: destination.stat().st_size})["a"] == destination.stat().st_size


def test_changed_wal_and_absent_index_refuse_without_repair_or_snapshot(tmp_path):
    with original_wal(tmp_path / "original") as (path, writer):
        closure = source_closure(path.parent)
        observation = add_sqlite_source(closure, path.name, "a", wal=True)
        append_row(writer, 4)
        destination = tmp_path / "refused/ledger.sqlite3"
        with pytest.raises(publisher.PublicationError, match="source changed"):
            publisher.sqlite_backup(path, destination, 1 << 20, wal=True,
                                    source_observation=observation, closure=closure)
        assert not destination.exists()
        # A fixture with no index cannot cause read-only publication to create one.
        missing = tmp_path / "missing-index"
        missing.mkdir()
        for source in (path, Path(str(path) + "-wal")):
            (missing / source.name).write_bytes(source.read_bytes())
        before = (missing / path.name).read_bytes()
        with pytest.raises(publisher.PublicationError, match="existing SHM"):
            add_sqlite_source(source_closure(missing), path.name, "a", wal=True)
        assert (missing / path.name).read_bytes() == before
        assert not (missing / (path.name + "-shm")).exists()


def test_source_sidecars_count_toward_owner_and_zone_caps(tmp_path):
    with original_wal(tmp_path / "original") as (path, _):
        main_bytes = path.stat().st_size
        # Both would admit the main file alone, but WAL + SHM exceed them.
        for closure in (source_closure(path.parent, cap=f"{main_bytes}B"),
                        source_closure(path.parent, zone=main_bytes)):
            with pytest.raises(publisher.PublicationError, match="cap exceeded"):
                add_sqlite_source(closure, path.name, "a", wal=True)
        journal = Path(str(path) + "-journal")
        journal.write_bytes(b"uncertain original rollback journal")
        with pytest.raises(publisher.PublicationError, match="rollback journal"):
            add_sqlite_source(source_closure(path.parent), path.name, "a", wal=True)
        assert journal.read_bytes() == b"uncertain original rollback journal"


def closed_report(metadata):
    from native_cold_bundle.receipt_inventory import APPROVED_DURATION_US
    checkpoint = metadata["checkpoint"]
    return {"schema": "crypto.v3.resident_run.v1", "run_key": "a" * 64,
            "runtime_error": None, "phase": "Closed", "confirmed_phase": "Decision",
            "committed_cuts": 1, "checkpoint_writes": 1, "stop_reason": "DurationElapsed",
            "started_at_us": 1, "ended_at_us": 1 + APPROVED_DURATION_US, "decision_at_us": 1,
            "decision_hash": checkpoint["chain_head"],
            "checkpoint_observation": {"file": checkpoint["file"], "writes": 1, "observed_at_us": 4},
            "economics": {"chain_head": checkpoint["chain_head"], "chain_seq": checkpoint["chain_ordinal"],
                          "as_of_us": 1, "prefix_confirmed": True, "writer_failure": None,
                          "queued_rows": 0, "pending_boundaries": 0},
            "tape_maintenance": {"observed": True, "in_flight": False,
                                 "completion_ready": False, "error": None}}


def test_successful_closed_report_cannot_certify_new_checkpoint_with_unchanged_chain(tmp_path):
    path = tmp_path / "original/ledger.sqlite3"
    create_closed_native_sqlite(path)
    with closing(publisher.open_immutable_sqlite(path)) as reader:
        earlier = publisher.read_ledger(reader, "a" * 64, "")
    report = closed_report(earlier)
    validate_closed_ledger(report, earlier)
    with closing(sqlite3.connect(path)) as writer:
        pointer = {"path": "state/" + "d" * 64 + ".cpipc", "bytes": 2, "sha256": "d" * 64}
        body = publisher.canonical({"chain": {"seq": 1, "head": earlier["tail"]["chain_head"]},
                                    "state": pointer}).decode()
        writer.execute("INSERT INTO ledger VALUES(3,'Checkpoint',3,?,1,?)", (body, b"b" * 32))
        writer.commit()
    with closing(publisher.open_immutable_sqlite(path)) as reader:
        current = publisher.read_ledger(reader, "a" * 64, "")
    assert current["tail"]["chain_head"] == earlier["tail"]["chain_head"]
    before = path.read_bytes()
    with pytest.raises(publisher.PublicationError, match="checkpoint differs"):
        validate_closed_ledger(report, current)
    validate_closed_ledger(closed_report(current), current)
    assert path.read_bytes() == before


def test_report_binding_refuses_later_wal_effect_and_unconfirmed_or_outside_run_checkpoint(tmp_path):
    with original_wal(tmp_path / "original") as (path, _):
        with closing(publisher.open_immutable_sqlite(path)) as stale:
            earlier = publisher.read_ledger(stale, "a" * 64, "")
        report = closed_report(earlier)
        validate_closed_ledger(report, earlier)
        closure = source_closure(path.parent)
        observation = add_sqlite_source(closure, path.name, "a", wal=True)
        with closing(observation.open_reader(closure)) as current:
            actual = publisher.read_ledger(current, "a" * 64, "")
        with pytest.raises(publisher.PublicationError, match="chain differs"):
            validate_closed_ledger(report, actual)
        for field, value in (("prefix_confirmed", False), ("writer_failure", "disk failure"),
                             ("queued_rows", 1), ("pending_boundaries", 1), ("as_of_us", 0)):
            changed = deepcopy(report)
            changed["economics"][field] = value
            with pytest.raises(publisher.PublicationError, match="not completely confirmed"):
                validate_closed_ledger(changed, earlier)
        for field, value in (("observed_at_us", 1), ("observed_at_us", report["ended_at_us"] + 1)):
            changed = deepcopy(report)
            changed["checkpoint_observation"][field] = value
            with pytest.raises(publisher.PublicationError, match="does not cover"):
                validate_closed_ledger(changed, earlier)
        legacy = deepcopy(report)
        del legacy["checkpoint_observation"]
        with pytest.raises(publisher.PublicationError, match="lacks checkpoint"):
            validate_closed_ledger(legacy, earlier)
        incomplete = deepcopy(report)
        del incomplete["economics"]["writer_failure"]
        with pytest.raises(publisher.PublicationError, match="not completely confirmed"):
            validate_closed_ledger(incomplete, earlier)
