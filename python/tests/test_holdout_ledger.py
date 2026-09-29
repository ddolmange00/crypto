"""Holdout ledger (PLAN I21-a · C10-11): chain, tamper detection, seed once, verify output, canonical lines, T134, read-only probe."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from crypto_contracts.canon import encode_canonical, tagged_hash
from crypto_etl import holdout
from crypto_etl.__main__ import main
from crypto_etl.holdout import Entry, HoldoutError, Window, utc_us

CANONICAL_RS = Path(__file__).resolve().parents[2] / "rust" / "crypto-domain" / "src" / "canonical.rs"
NOW_US = utc_us(2026, 9, 24, 1)


def _entries() -> list[Entry]:
    return [
        Entry(holdout.KIND_BURNED, "B01", ("BTC",), Window(utc_us(2020, 1, 1), utc_us(2025, 1, 1)), "LAB 5y", "session.md:4"),
        Entry(
            holdout.KIND_BURNED,
            "B05",
            holdout.CORE_SYMBOLS,
            Window(utc_us(2026, 5, 15, 15), utc_us(2026, 9, 23, 5, 24, 1, 159000), end_open=True),
            "Arm A exposure",
            "logs/v3_runtime.log",
        ),
        Entry(
            holdout.KIND_FINAL_LOCK,
            "HF1-KRAKEN",
            ("BTC", "ETH", "XRP"),
            Window(utc_us(2018, 1, 1), utc_us(2020, 1, 1)),
            "D-35 (a)",
            "STRATEGY.md:54",
            {"kraken_archive_sha256": "e6" * 32},
            "HF1",
        ),
    ]


def _seed(root: Path, entries: list[Entry] | None = None) -> Path:
    (root / "config" / "v3").mkdir(parents=True, exist_ok=True)
    holdout.seed_ledger(root, entries=_entries() if entries is None else entries, now_us=NOW_US)
    return root / holdout.LEDGER_PATH


def _lines(path: Path) -> list[bytes]:
    data = path.read_bytes()
    assert data.endswith(b"\n") and b"\r" not in data
    return data[:-1].split(b"\n")


def _rewrite(path: Path, index: int, edit: Callable[[dict[str, Any]], None]) -> None:
    """Replaces line ``index`` with the canonical bytes of the edited row (the line stays canonical and well-formed)."""
    lines = _lines(path)
    row = json.loads(lines[index])
    edit(row)
    lines[index] = encode_canonical(row)
    path.write_bytes(b"\n".join(lines) + b"\n")


def test_seed_chains_each_line_to_the_previous_line_sha256(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    prev_sha256 = "0" * 64
    for seq, line in enumerate(_lines(path), start=1):
        row = json.loads(line)
        assert (row["seq"], row["prev_sha256"], row["created_at_us"], row["schema"]) == (seq, prev_sha256, NOW_US, holdout.SCHEMA)
        prev_sha256 = hashlib.sha256(line).hexdigest()
    summary = holdout.verify_ledger(path)
    assert (summary.rows, summary.final_locked, summary.burned, summary.last_sha256) == (3, 1, 2, prev_sha256)


def test_middle_line_tamper_is_detected_by_the_next_line(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    _rewrite(path, 0, lambda row: row["window"].update(t1_us=utc_us(2024, 1, 1)))
    with pytest.raises(HoldoutError, match=r"line 2: prev_sha256 .* does not match the previous line"):
        holdout.verify_ledger(path)


def test_last_line_tamper_is_a_documented_limit(tmp_path: Path) -> None:
    """Module-docs limit: a valid edit of the last line still verifies; only the external last_sha256 anchor shows it."""
    path = _seed(tmp_path)
    anchor = holdout.verify_ledger(path).last_sha256
    _rewrite(path, 2, lambda row: row.update(reason="edited after the seed"))
    tampered = holdout.verify_ledger(path)
    assert tampered.status_line() == "chain=ok final_locked=1 burned=2"
    assert tampered.last_sha256 != anchor


def test_seed_runs_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _seed(tmp_path)
    before = path.read_bytes()
    with pytest.raises(HoldoutError, match="already exists"):
        holdout.seed_ledger(tmp_path, entries=_entries(), now_us=NOW_US + 1)
    assert main(["holdout", "seed", "--root", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "already exists" in captured.err
    assert path.read_bytes() == before


def test_verify_cli_prints_exact_status_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _seed(tmp_path)
    assert main(["holdout", "verify", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "chain=ok final_locked=1 burned=2\n"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert main(["holdout", "verify", "--root", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "CR bytes" in captured.err


def _rust_golden() -> tuple[str, str, str]:
    """(TEST_TAG, canonical bytes hex, tagged hash hex) of `matches_python_json_dumps_golden` in canonical.rs."""
    source = CANONICAL_RS.read_text(encoding="utf-8")
    tag = re.search(r'const TEST_TAG: &str = "([^"]+)";', source)
    raw = re.search(r'encode_hex\(&bytes\),\s*"([0-9a-f\\\s]+)"', source)
    tagged = re.search(r'encode_hex\(&tagged_hash\(TEST_TAG, &bytes\)\),\s*"([0-9a-f]{64})"', source)
    assert tag and raw and tagged, "golden values not found in canonical.rs"
    return tag.group(1), re.sub(r"\\\s*", "", raw.group(1)), tagged.group(1)


def test_lines_use_the_rust_canonical_encoding(tmp_path: Path) -> None:
    tag, expected_hex, expected_tagged = _rust_golden()
    value = {"b": 1, "a": {"d": True, "c": None}, "A": "x", "\u00e9": [-(2**63), 'q"\\n\t\x01\x7f\u00e9'], "z": "y"}
    data = encode_canonical(value)
    assert data.hex() == expected_hex
    assert tagged_hash(tag, data).hex() == expected_tagged

    path = _seed(tmp_path)
    lines = _lines(path)
    assert all(encode_canonical(json.loads(line)) == line for line in lines)
    row = json.loads(lines[0])
    spaced = json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")
    path.write_bytes(b"\n".join([spaced, *lines[1:]]) + b"\n")
    with pytest.raises(HoldoutError, match=r"line 1: not canonical JSON"):
        holdout.verify_ledger(path)
    row["window"]["t0_us"] = float(row["window"]["t0_us"])
    floated = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    path.write_bytes(b"\n".join([floated, *lines[1:]]) + b"\n")
    with pytest.raises(HoldoutError, match=r"line 1: float at `\$\.window\.t0_us`"):
        holdout.verify_ledger(path)


def test_final_lock_overlapping_a_burned_window_is_refused(tmp_path: Path) -> None:
    """T134 at the ledger level: no FINAL cell inside a BURNED window; an open BURNED end reaches +∞."""
    overlapping = _entries()
    overlapping[2] = Entry(
        holdout.KIND_FINAL_LOCK, "HF1-KRAKEN", ("BTC",), Window(utc_us(2019, 1, 1), utc_us(2020, 1, 2)), "D-35 (a)", "STRATEGY.md:54", None, "HF1"
    )
    with pytest.raises(HoldoutError, match=r"FINAL_LOCK HF1-KRAKEN overlaps BURNED B01 \(line 1\) for \['BTC'\] \(T134\)"):
        _seed(tmp_path, overlapping)
    after_open_end = Entry(
        holdout.KIND_FINAL_LOCK, "HF2-BNB", ("BNB",), Window(utc_us(2026, 10, 1), utc_us(2026, 11, 1)), "later cell", "x", None, "HF2"
    )
    with pytest.raises(HoldoutError, match=r"FINAL_LOCK HF2-BNB overlaps BURNED B05"):
        _seed(tmp_path, [*_entries(), after_open_end])
    assert not (tmp_path / holdout.LEDGER_PATH).exists()


def test_store_probe_reads_first_rows_read_only(tmp_path: Path) -> None:
    store = tmp_path / "store"
    store.mkdir()
    db = store / "runtime.sqlite3"
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript(
            """
            CREATE TABLE fills (id INTEGER PRIMARY KEY, observed_at TEXT, qty REAL);
            INSERT INTO fills VALUES (1, '2026-08-08T06:30:40+00:00', 1.0), (2, '2026-01-01T00:00:00+00:00', 2.0);
            CREATE TABLE sync_state (k TEXT PRIMARY KEY, floor_open_ms INTEGER, written_at REAL);
            INSERT INTO sync_state VALUES ('BTCUSDT', 1784949300000, 1790000000.5);
            CREATE TABLE marks (k TEXT PRIMARY KEY, written_at_us INTEGER) WITHOUT ROWID;
            INSERT INTO marks VALUES ('a', 1);
            """
        )
    before = db.read_bytes()
    assert holdout.measure_store_first_row(store) == (utc_us(2026, 7, 25, 3, 15), "runtime.sqlite3:sync_state.floor_open_ms")
    assert db.read_bytes() == before


def test_research_and_validation_kinds_verify_and_never_overlap() -> None:
    """EVID-00 (PLAN I33, 2026-09-29): the two declared kinds load, VALIDATION needs a unit, and a
    VALIDATION window overlapping a RESEARCH window of a shared symbol is refused (Rust parity:
    `rust/crypto-store/tests/holdout.rs` declared_validation_locks_evaluation_not_reads)."""
    base = dict(identity=None, source="python/tests/test_holdout_ledger.py", symbols=("BTC",), venue="*", reason="test")
    research = holdout.Entry(kind="RESEARCH", id="RES-T", window=Window(utc_us(2022, 1, 1), utc_us(2023, 1, 1)), unit=None, **base)
    validation = holdout.Entry(kind="VALIDATION", id="VAL-T", window=Window(utc_us(2023, 1, 1), utc_us(2023, 4, 1)), unit="VALT", **base)
    summary = holdout.verify_ledger_bytes(holdout.encode_ledger([research, validation], utc_us(2026, 9, 29)))
    assert summary.status_line() == "chain=ok final_locked=0 burned=0 research=1 validation=1"
    overlapping = holdout.Entry(kind="VALIDATION", id="VAL-X", window=Window(utc_us(2022, 6, 1), utc_us(2022, 7, 1)), unit="VALX", **base)
    with pytest.raises(holdout.HoldoutError, match=r"VALIDATION VAL-X overlaps RESEARCH RES-T \(line 1\) for \['BTC'\] \(EVID-00\)"):
        holdout.verify_ledger_bytes(holdout.encode_ledger([research, overlapping], utc_us(2026, 9, 29)))
    no_unit = holdout.Entry(kind="VALIDATION", id="VAL-N", window=validation.window, unit=None, **base)
    with pytest.raises(holdout.HoldoutError, match="a VALIDATION row needs a unit"):
        holdout.verify_ledger_bytes(holdout.encode_ledger([no_unit], utc_us(2026, 9, 29)))
