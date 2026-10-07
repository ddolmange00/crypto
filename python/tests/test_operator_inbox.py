"""operator_command — the single operator-inbox writer (ARCHITECTURE.md §4-3, appendix S-11).

Every write goes to a pytest temp data root; the repository's ``data/`` is only ever resolved as a
path (``inbox_path()``), never opened.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sqlite3
import time
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

from crypto_contracts.operator_inbox import (
    ACTIVATION_TABLE_DEFINITION,
    INBOX_PATH_IN_DATA_ROOT,
    KILL_CLEAR,
    KILL_ENTRIES,
    KILL_FLATTEN,
    OPERATOR_COMMANDS,
    TABLE_DEFINITION,
    inbox_path,
    operator_command,
    package_activation,
    read_activation_request,
    NATIVE_ACTIVATION_CALLER,
)
from crypto_contracts import operator_inbox as writer

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA = REPO_ROOT / "rust" / "crypto-domain" / "schemas" / "control" / "operator_command.v1.json"
SOURCE = "test:operator_inbox"


def _rows(data_root: Path) -> list[tuple]:
    with closing(sqlite3.connect(inbox_path(data_root))) as connection:
        return connection.execute(
            "SELECT seq, nonce, command, reason, requested_by, requested_at_us "
            "FROM operator_command ORDER BY seq"
        ).fetchall()


def test_each_mode_appends_one_row_in_seq_order(tmp_path: Path) -> None:
    assert not inbox_path(tmp_path).exists()
    before = time.time_ns() // 1_000
    records = [
        operator_command(mode, f"  note {index} ", SOURCE, data_root=tmp_path)
        for index, mode in enumerate((KILL_ENTRIES, KILL_FLATTEN, KILL_CLEAR))
    ]
    after = time.time_ns() // 1_000

    rows = _rows(tmp_path)  # the inbox was created by the first write
    assert rows == [dataclasses.astuple(record) for record in records]
    assert [(row[0], row[2], row[3], row[4]) for row in rows] == [
        (1, KILL_ENTRIES, "note 0", SOURCE),
        (2, KILL_FLATTEN, "note 1", SOURCE),
        (3, KILL_CLEAR, "note 2", SOURCE),
    ]
    assert len({row[1] for row in rows}) == 3  # a fresh nonce per command
    assert all(before <= row[5] <= after for row in rows)


def test_the_same_nonce_twice_is_one_row(tmp_path: Path) -> None:
    first = operator_command(KILL_FLATTEN, "drill", SOURCE, data_root=tmp_path, nonce="n-1")
    again = operator_command(KILL_FLATTEN, " drill ", SOURCE, data_root=tmp_path, nonce="n-1")

    assert again == first  # the ORIGINAL row: same seq, same requested_at_us
    assert len(_rows(tmp_path)) == 1


def test_a_nonce_never_names_two_commands(tmp_path: Path) -> None:
    operator_command(KILL_FLATTEN, "drill", SOURCE, data_root=tmp_path, nonce="n-1")

    with pytest.raises(ValueError, match="different command"):
        operator_command(KILL_CLEAR, "drill", SOURCE, data_root=tmp_path, nonce="n-1")
    assert [row[2] for row in _rows(tmp_path)] == [KILL_FLATTEN]


@pytest.mark.parametrize("mode", ["KILL_ALL", "kill_flatten", "KILL_CLEAR ", "", None])
def test_an_unknown_mode_is_refused_before_the_disk(tmp_path: Path, mode) -> None:
    with pytest.raises(ValueError, match="mode must be one of"):
        operator_command(mode, "drill", SOURCE, data_root=tmp_path)
    assert not inbox_path(tmp_path).parent.exists()


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_a_blank_reason_is_refused_before_the_disk(tmp_path: Path, reason) -> None:
    with pytest.raises(ValueError, match="reason must be non-empty"):
        operator_command(KILL_FLATTEN, reason, SOURCE, data_root=tmp_path)
    assert not inbox_path(tmp_path).parent.exists()


@pytest.mark.parametrize("source", ["", "   ", None])
def test_a_blank_source_is_refused_before_the_disk(tmp_path: Path, source) -> None:
    with pytest.raises(ValueError, match="source must be non-empty"):
        operator_command(KILL_FLATTEN, "drill", source, data_root=tmp_path)
    assert not inbox_path(tmp_path).parent.exists()


def test_the_table_itself_refuses_an_unknown_command_or_a_null_reason(tmp_path: Path) -> None:
    operator_command(KILL_CLEAR, "drill", SOURCE, data_root=tmp_path)
    with closing(sqlite3.connect(inbox_path(tmp_path))) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute(
                "INSERT INTO operator_command (nonce, command, reason) VALUES ('a', 'KILL_ALL', 'r')"
            )
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            connection.execute(
                "INSERT INTO operator_command (nonce, command, reason) VALUES ('b', 'KILL_CLEAR', NULL)"
            )


def test_an_unwritable_inbox_raises(tmp_path: Path) -> None:
    inbox_path(tmp_path).mkdir(parents=True)  # a directory where the SQLite file belongs

    with pytest.raises(sqlite3.OperationalError):
        operator_command(KILL_FLATTEN, "drill", SOURCE, data_root=tmp_path)


def test_a_missing_data_root_is_refused_not_invented(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        operator_command(KILL_FLATTEN, "drill", SOURCE, data_root=tmp_path / "absent")
    assert not (tmp_path / "absent").exists()


def test_the_table_is_the_architecture_definition_verbatim(tmp_path: Path) -> None:
    architecture = (REPO_ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    row = re.search(r"^\| inbox 테이블 \| `([^`]+)` \|$", architecture, re.MULTILINE)
    assert row is not None, "ARCHITECTURE.md §4-3 'inbox 테이블' row not found"
    assert TABLE_DEFINITION == row.group(1)

    operator_command(KILL_CLEAR, "drill", SOURCE, data_root=tmp_path)
    with closing(sqlite3.connect(inbox_path(tmp_path))) as connection:
        (stored,) = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'operator_command'"
        ).fetchone()
    assert stored == f"CREATE TABLE {TABLE_DEFINITION}"


def test_the_schema_registry_matches_the_writer(tmp_path: Path) -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    operator_command(KILL_CLEAR, "drill", SOURCE, data_root=tmp_path)
    with closing(sqlite3.connect(inbox_path(tmp_path))) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(operator_command)")]

    assert list(schema["properties"]) == columns
    assert schema["required"] == columns
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]["command"]["enum"]) == OPERATOR_COMMANDS
    assert schema["x-sqlite"]["table"] == "operator_command"
    assert schema["x-sqlite"]["definition"] == TABLE_DEFINITION
    assert schema["x-sqlite"]["path"] == (Path("data") / INBOX_PATH_IN_DATA_ROOT).as_posix()


def test_the_default_location_is_storage_contract_row_e() -> None:
    policy = tomllib.loads(
        (REPO_ROOT / "config" / "v3" / "storage_policy.toml").read_text(encoding="utf-8")
    )
    (row,) = [store for store in policy["store"] if store["id"] == "e"]
    paths = row["path"].split(" · ")
    assert (REPO_ROOT / paths[0]).resolve() == inbox_path().resolve()
    assert row["cap"]["bytes"] == "50MB" and row["zone"] == "Z5"
    assert {Path(path).name for path in paths} >= {
        "control_inbox.sqlite3", "control_inbox.sqlite3-wal", "control_inbox.sqlite3-shm",
        "control_inbox.sqlite3-journal", "control_inbox.sqlite3.lock",
    }


def activation_body(**overrides) -> bytes:
    return json.dumps({
        "schema": "crypto.v3.package_activation.v1", "command_id": "original-command",
        "nonce": "original-nonce", "requested_at": 1234567890123456,
        "expected_generation": 9007199254740993, "expected_kill_epoch": 7,
        "active": [{"key": {"id": "REFERENCE", "version": "1.0.0"},
                    "content_hash": "ab" * 32, "ir_hash": "cd" * 32, "priority": -2,
                    "symbols": ["BNB", "XRP", "ETH", "SOL", "BTC"],
                    "scenario_tfs": ["H4", "H1"]}],
    } | overrides).encode()


def test_activation_uses_original_native_body_and_separate_transport_cursor(tmp_path, monkeypatch):
    original = operator_command(KILL_ENTRIES, "original kill", SOURCE, data_root=tmp_path, nonce="kill-1")
    monkeypatch.setattr(writer.time, "time_ns", lambda: 2345678901234567_000)
    raw = activation_body()
    record = package_activation(raw, NATIVE_ACTIVATION_CALLER, data_root=tmp_path)
    request, body, request_hash = read_activation_request(raw)
    expected_body = (
        b'{"active":[{"content_hash":"' + b'ab' * 32 + b'","ir_hash":"' + b'cd' * 32
        + b'","key":{"id":"REFERENCE","version":"1.0.0"},"priority":-2,'
        b'"scenario_tfs":["H1","H4"],"symbols":["BTC","ETH","SOL","XRP","BNB"]}],'
        b'"command_id":"original-command","expected_generation":9007199254740993,'
        b'"expected_kill_epoch":7,"nonce":"original-nonce","requested_at":1234567890123456,'
        b'"schema":"crypto.v3.package_activation.v1"}'
    )
    assert body == expected_body and len(body) == 494
    assert request_hash == "4671070c99ebc29db543043647c5baf9c3d79e4e15d6d929ccd22afd609493d4"
    assert record.seq == 1 and original.seq == 1
    assert record.request_body == body and record.request_hash == request_hash
    assert request["requested_at"] == 1234567890123456
    assert request["expected_generation"] == 9007199254740993
    assert request["active"][0]["symbols"] == ["BTC", "ETH", "SOL", "XRP", "BNB"]
    assert request["active"][0]["scenario_tfs"] == ["H1", "H4"]
    assert record.submitted_at_us == 2345678901234567
    assert record.storage.measured_existing_bytes < record.storage.reserved_peak_bytes
    assert record.storage.reserved_peak_bytes <= record.storage.cap_bytes == 50 << 20
    assert _rows(tmp_path) == [dataclasses.astuple(original)]
    following = operator_command(KILL_FLATTEN, "later kill", SOURCE, data_root=tmp_path, nonce="kill-2")
    assert following.seq == 2
    with closing(sqlite3.connect(inbox_path(tmp_path))) as connection:
        assert connection.execute("SELECT sql FROM sqlite_master WHERE name='operator_command'").fetchone() == (
            f"CREATE TABLE {TABLE_DEFINITION}",
        )
        assert connection.execute("SELECT sql FROM sqlite_master WHERE name='package_activation'").fetchone() == (
            f"CREATE TABLE {ACTIVATION_TABLE_DEFINITION}",
        )


def test_activation_retry_preserves_original_time_and_rejects_id_or_nonce_conflict(tmp_path, monkeypatch):
    monkeypatch.setattr(writer.time, "time_ns", lambda: 1000_000)
    first = package_activation(activation_body(), NATIVE_ACTIVATION_CALLER, data_root=tmp_path)
    monkeypatch.setattr(writer.time, "time_ns", lambda: 9999_000)
    reordered = json.loads(activation_body())
    reordered["active"][0]["symbols"].reverse()
    second = package_activation(json.dumps(reordered).encode(), NATIVE_ACTIVATION_CALLER, data_root=tmp_path)
    assert second == first and second.submitted_at_us == 1000
    for changed in ({"expected_kill_epoch": 8}, {"command_id": "new-id"}, {"nonce": "new-nonce"}):
        with pytest.raises(ValueError, match="different original request"):
            package_activation(activation_body(**changed), NATIVE_ACTIVATION_CALLER, data_root=tmp_path)
    with closing(sqlite3.connect(inbox_path(tmp_path))) as connection:
        assert connection.execute("SELECT count(*) FROM package_activation").fetchone() == (1,)
        assert connection.execute("SELECT count(*) FROM operator_command").fetchone() == (0,)


def test_activation_invalid_shape_budget_or_caller_refuses_before_disk(tmp_path):
    cases = [activation_body(command="KILL_CLEAR"), activation_body(expected_generation=True),
             activation_body(requested_at=1.25), b" " * (writer.MAX_ACTIVATION_REQUEST_BYTES + 1),
             b'{"schema":1,"schema":2}', activation_body(expected_generation=1 << 63)]
    for raw in cases:
        with pytest.raises(ValueError):
            package_activation(raw, NATIVE_ACTIVATION_CALLER, data_root=tmp_path)
    with pytest.raises(ValueError, match="fixed native CLI wrapper"):
        package_activation(activation_body(), "unapproved-direct-caller", data_root=tmp_path)
    assert not inbox_path(tmp_path).parent.exists()


def test_activation_full_physical_boundary_rolls_back_and_preserves_original_kill_ack(tmp_path):
    original = operator_command(KILL_ENTRIES, "original", SOURCE, data_root=tmp_path, nonce="kill-original")
    policy = (REPO_ROOT / "config/v3/storage_policy.toml").read_text(encoding="utf-8")
    path = tmp_path / "boundary-policy.toml"
    # A smaller fixture storage cap makes the real page allocation fail without growing 50MiB.
    path.write_text(policy.replace('bytes = "50MB", alarm = "64KB", zone = "Z5"',
                                   'bytes = "128KB", alarm = "64KB", zone = "Z5"'), encoding="utf-8")
    raw = activation_body(command_id="original-" + "a" * 32768)
    assert len(raw) < writer.MAX_ACTIVATION_REQUEST_BYTES
    with pytest.raises(sqlite3.OperationalError, match="full"):
        package_activation(raw, NATIVE_ACTIVATION_CALLER, data_root=tmp_path, storage_policy=path)
    assert _rows(tmp_path) == [dataclasses.astuple(original)]
    assert operator_command(KILL_ENTRIES, "original", SOURCE, data_root=tmp_path,
                            nonce="kill-original") == original
    with closing(sqlite3.connect(inbox_path(tmp_path))) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='package_activation'").fetchone() is None
    assert sum(writer._regular_bytes(Path(str(inbox_path(tmp_path)) + suffix))
               for suffix in ("", "-wal", "-shm", "-journal", ".lock")) <= 128 << 10


def test_activation_wal_index_and_pinned_reader_are_inside_the_same_physical_cap(tmp_path):
    original = operator_command(KILL_ENTRIES, "original", SOURCE, data_root=tmp_path, nonce="kill-1")
    with closing(sqlite3.connect(inbox_path(tmp_path), isolation_level=None)) as reader:
        assert reader.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        reader.execute("BEGIN")
        assert reader.execute("SELECT seq FROM operator_command").fetchall() == [(original.seq,)]
        record = package_activation(activation_body(), NATIVE_ACTIVATION_CALLER, data_root=tmp_path)
        actual = sum(writer._regular_bytes(Path(str(inbox_path(tmp_path)) + suffix))
                     for suffix in ("", "-wal", "-shm", "-journal", ".lock"))
        assert record.storage.journal_mode == "wal"
        assert actual <= record.storage.reserved_peak_bytes <= record.storage.cap_bytes
        assert reader.execute("SELECT seq FROM operator_command").fetchall() == [(original.seq,)]
        reader.execute("COMMIT")
    assert _rows(tmp_path) == [dataclasses.astuple(original)]


def test_activation_free_space_probe_failure_cannot_ack_or_alter_original_rows(tmp_path, monkeypatch):
    original = operator_command(KILL_FLATTEN, "original", SOURCE, data_root=tmp_path, nonce="kill-1")
    def unavailable(_path):
        raise OSError("original free-space probe failed")
    monkeypatch.setattr(writer.shutil, "disk_usage", unavailable)
    with pytest.raises(OSError, match="original free-space probe"):
        package_activation(activation_body(), NATIVE_ACTIVATION_CALLER, data_root=tmp_path)
    assert _rows(tmp_path) == [dataclasses.astuple(original)]
