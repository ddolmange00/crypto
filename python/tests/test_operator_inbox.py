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
    INBOX_PATH_IN_DATA_ROOT,
    KILL_CLEAR,
    KILL_ENTRIES,
    KILL_FLATTEN,
    OPERATOR_COMMANDS,
    TABLE_DEFINITION,
    inbox_path,
    operator_command,
)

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
    assert (REPO_ROOT / row["path"]).resolve() == inbox_path().resolve()
