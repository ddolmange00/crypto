"""crypto_etl.legacy_export (PLAN I20-d C10-01 · C10-16). Every test works on SQLite files and IPC files it
creates under its own tmp_path; no repository data is read or written."""

import argparse
import decimal
import hashlib
import json
import sqlite3

import pyarrow as pa
import pytest

from crypto_contracts.canon import TaggedHasher, bytes_value, encode_canonical, f64_bits_value, i128_value
from crypto_etl import legacy_export as le

T0 = "2026-09-18T08:07Z"
T1 = "2026-09-22T22:40:29Z"
PREFLIGHT = le.Preflight(min_free_bytes=10 << 30, write_multiplier_milli=1500)


def plenty(_path):
    return 1 << 62


def build_db(path, ddl, rows):
    connection = sqlite3.connect(path)
    connection.execute(ddl)
    table = ddl.split()[2]
    connection.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(rows[0]))})", rows)
    connection.commit()
    connection.close()
    return path


def read_export(result):
    tables = []
    for part in result.manifest["parts"]:
        with pa.OSFile(str(result.job_dir / part["file"])) as source:
            tables.append(pa.ipc.open_stream(source).read_all())
    return pa.concat_tables(tables)


def snapshot(directory):
    return {path.name: (path.stat().st_size, path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest()) for path in directory.iterdir() if path.is_file()}


# ---------------------------------------------------------------- golden: rust/crypto-store/tests/retention.rs fixture

RUST_SCHEMA = pa.schema(
    [
        ("ts", pa.timestamp("us", tz="UTC")),
        ("symbol", pa.string()),
        ("px_e8", pa.int64()),
        ("qty_e8", pa.decimal128(38, 8)),
        ("ratio_f64", pa.float64()),
        ("ok", pa.bool_()),
        ("blob", pa.binary()),
        ("digest", pa.binary(32)),
        ("small", pa.int8()),
        ("n", pa.null()),
    ]
)
ROWS_A = [
    (1_700_000_000_000_000, "BTC", 6_512_345_678_900, 150_000_000, 0.25, True, b"\x00\x01", bytes([7] * 32), -3),
    (1_700_000_060_000_000, 'ETH "q"\n\\', None, -1, -0.0, None, None, None, 127),
    (None, None, -(2**63), 10**30, float("nan"), False, b"", bytes([255] * 32), None),
]
ROWS_B = [
    (1_700_000_120_000_000, "SOL é", 1, 0, 1e300, True, b"\xff", bytes(32), 0),
    (1_700_000_180_000_000, "XRP", -1, None, None, False, b"xyz", None, -128),
]
# logical_hash_is_the_schema_then_the_canonical_rows_in_file_order: sources a (rows_a[..2], rows_a[2..]) then b.
RUST_FIXTURE_LOGICAL_HASH = "8074320480a7e6d124641b8436fb77c99cd776122ac48293c7eda72f7865d67f"


def build_rust_batch(rows):
    ts, symbol, px, qty, ratio, ok, blob, digest, small = zip(*rows)
    return pa.RecordBatch.from_arrays(
        [
            pa.array(ts, pa.timestamp("us", tz="UTC")),
            pa.array(symbol, pa.string()),
            pa.array(px, pa.int64()),
            pa.array([None if v is None else decimal.Decimal(f"{v}E-8") for v in qty], pa.decimal128(38, 8)),
            pa.array(ratio, pa.float64()),
            pa.array(ok, pa.bool_()),
            pa.array(blob, pa.binary()),
            pa.array(digest, pa.binary(32)),
            pa.array(small, pa.int8()),
            pa.nulls(len(rows)),
        ],
        schema=RUST_SCHEMA,
    )


def test_logical_hash_matches_the_rust_retention_fixture_formula_and_golden(tmp_path):
    # Independent re-statement of the Rust test: expected_schema_json → expected_row_json per row.
    expected = TaggedHasher("crypto.v3.archive.rows.v2")
    column = lambda label: {"nullable": True, "type": label}  # noqa: E731
    schema = encode_canonical(
        {
            "ts": column("timestamp(us,UTC)"),
            "symbol": column("utf8"),
            "px_e8": column("int64"),
            "qty_e8": column("decimal128(38,8)"),
            "ratio_f64": column("float64"),
            "ok": column("bool"),
            "blob": column("binary"),
            "digest": column("fixed_size_binary(32)"),
            "small": column("int8"),
            "n": column("null"),
        }
    )
    expected.update(len(schema).to_bytes(8, "big") + schema)
    for ts, symbol, px, qty, ratio, ok, blob, digest, small in ROWS_A + ROWS_B:
        row = encode_canonical(
            {
                "ts": ts,
                "symbol": symbol,
                "px_e8": px,
                "qty_e8": None if qty is None else i128_value(qty),
                "ratio_f64": None if ratio is None else f64_bits_value(ratio),
                "ok": ok,
                "blob": None if blob is None else bytes_value(blob),
                "digest": None if digest is None else bytes_value(digest),
                "small": small,
                "n": None,
            }
        )
        expected.update(len(row).to_bytes(8, "big") + row)

    sources = []
    for name, batches in (("a", [ROWS_A[:2], ROWS_A[2:]]), ("b", [ROWS_B])):
        path = tmp_path / f"{name}.arrows"
        with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_stream(sink, RUST_SCHEMA) as writer:
            for rows in batches:
                writer.write_batch(build_rust_batch(rows))
        sources.append(path)
    sealed = le.compute_ipc_logical_hash(sources)

    assert le.LOGICAL_ROWS_HASH_TAG == "crypto.v3.archive.rows.v2"
    assert sealed["rows"] == 5
    assert sealed["logical_hash"] == expected.hexdigest() == RUST_FIXTURE_LOGICAL_HASH
    # Same unscaled value 100, only the declared schema differs (logical_hash_binds_the_sealed_schema).
    reference = le.ArrowLogicalHasher(pa.schema([pa.field("q", pa.decimal128(38, 8))]))
    reference.update_batch(pa.RecordBatch.from_arrays([pa.array([decimal.Decimal("0.00000100")], pa.decimal128(38, 8))], names=["q"]))
    for data_type, nullable, value in ((pa.decimal128(38, 2), True, "1.00"), (pa.decimal128(18, 8), True, "0.00000100"), (pa.decimal128(38, 8), False, "0.00000100")):
        declared = pa.schema([pa.field("q", data_type, nullable=nullable)])
        hasher = le.ArrowLogicalHasher(declared)
        hasher.update_batch(pa.RecordBatch.from_arrays([pa.array([decimal.Decimal(value)], data_type)], schema=declared))
        assert hasher.finalize()[0] == 1
        assert hasher.finalize() != reference.finalize()
    with pytest.raises(le.LegacyExportError, match="allow-list"):
        le.ArrowLogicalHasher(pa.schema([("d", pa.date32())]))


# ---------------------------------------------------------------- type rule · mixed columns · hash equality · source untouched

MIXED_DDL = "CREATE TABLE t (id INTEGER PRIMARY KEY, i INTEGER, r REAL, s TEXT, b BLOB, z TEXT, m)"
MIXED_ROWS = [
    (3, -(2**63), 1e300, None, b"", None, 1.5),
    (1, 7, 0.5, 'a"\n', b"\x00\xff", None, 5),
    (2, None, -0.25, "é", None, None, "5"),
    (4, 2**63 - 1, None, "", b"x", None, b"\x01"),
    (5, 0, 2.0, "x", b"y", None, None),
]
MIXED_EXPORT_LOGICAL_HASH = "bb2dbc77859a09cfb5c0fbcc168072bb1455da71621998c14970b85d17a75cec"


def test_storage_classes_map_to_arrow_types_and_mixed_columns_become_tagged_utf8(tmp_path):
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    db = build_db(source_dir / "legacy.sqlite3", MIXED_DDL, MIXED_ROWS)
    before = snapshot(source_dir)

    result = le.create_legacy_export(db, "t", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)
    manifest = result.manifest
    table = read_export(result)

    assert [(f.name, str(f.type), f.nullable) for f in table.schema] == [
        ("id", "int64", True),
        ("i", "int64", True),
        ("r", "double", True),
        ("s", "string", True),
        ("b", "binary", True),
        ("z", "null", True),
        ("m", "string", True),
    ]
    assert table.to_pydict() == {
        "id": [1, 2, 3, 4, 5],
        "i": [7, None, -(2**63), 2**63 - 1, 0],
        "r": [0.5, -0.25, 1e300, None, 2.0],
        "s": ['a"\n', "é", None, "", "x"],
        "b": [b"\x00\xff", None, b"", b"x", b"y"],
        "z": [None] * 5,
        "m": ["5", '"5"', '{"f64b":"3ff8000000000000"}', '{"hex":"01"}', None],
    }
    assert manifest["mixed_columns"] == ["m"]
    assert manifest["mixed_cell_encoding"] == "crypto.v3.legacy_export.mixed_cell.v1"
    schema = {entry["name"]: entry for entry in manifest["schema"]}
    assert schema["m"]["storage_classes"] == {"integer": 1, "real": 1, "text": 1, "blob": 1, "null": 1}
    assert (schema["z"]["type"], schema["z"]["mixed"], schema["m"]["type"]) == ("null", False, "utf8")

    # SQLite-row hash = Arrow-part hash = independent re-read of the staged files = pinned golden.
    sources = manifest["logical_hash_sources"]
    reread = le.compute_ipc_logical_hash([result.job_dir / part["file"] for part in manifest["parts"]])
    assert sources["sqlite_rows"] == sources["arrow_parts"] == reread["logical_hash"] == manifest["logical_hash"]
    assert manifest["logical_hash"] == MIXED_EXPORT_LOGICAL_HASH
    assert (manifest["row_count"], manifest["key_min"], manifest["key_max"]) == (5, [1], [5])

    # Source untouched: same bytes, sizes, mtimes; no -wal/-shm/-journal appeared next to it.
    assert snapshot(source_dir) == before
    assert manifest["source"]["db"]["sha256"] == before["legacy.sqlite3"][2]
    assert (manifest["source"]["wal"], manifest["source"]["shm"], manifest["source"]["read_mode"]) == (None, None, "immutable")
    assert manifest["source"]["open_uri"].endswith("?mode=ro&immutable=1")
    assert manifest["consistency"] == {"ok": True, "table_rows": 5, "index_rows": {}, "integrity_check": ["ok"]}

    # Same source bytes, table and window = same job: a rerun is a no-op.
    again = le.create_legacy_export(db, "t", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)
    assert (again.reused, again.job_dir, again.manifest) == (True, result.job_dir, manifest)
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == [manifest["job_id"]]


# ---------------------------------------------------------------- window [t0, t1)


def test_window_is_half_open_per_unit_and_counts_unplaced_rows(tmp_path):
    t0, t1 = le.parse_utc_instant_us(T0), le.parse_utc_instant_us(T1)
    rows = [(index, us / 1e6, us, le.format_isoformat_utc(us)) for index, us in enumerate([t0 - 1, t0, t1 - 1, t1], start=1)]
    rows += [
        (5, None, None, None),
        (6, "x", "2026-09-19", 1789800000.0),
        (7, (t0 + 5_000_000) / 1e6, t0 + 5_000_000, "2026-09-19T00:00:00Z"),
    ]
    db = build_db(tmp_path / "w.sqlite3", "CREATE TABLE w (id INTEGER PRIMARY KEY, ts_s REAL, ts_us INTEGER, ts_iso TEXT)", rows)
    assert rows[1][3] == "2026-09-18T08:07:00+00:00" and rows[0][3] == "2026-09-18T08:06:59.999999+00:00"

    for column, unit, ids, unplaced in (("ts_s", "s", [2, 3, 7], 2), ("ts_us", "us", [2, 3, 7], 2), ("ts_iso", "iso", [2, 3], 3)):
        window = le.build_time_window(column, unit, T0, T1)
        result = le.create_legacy_export(db, "w", tmp_path / "out", preflight=PREFLIGHT, window=window, free_space=plenty)
        assert read_export(result).column("id").to_pylist() == ids, unit
        assert result.manifest["window"]["unplaced_rows"] == unplaced, unit
        assert result.manifest["window"]["interval"] == "[t0,t1)"
        plan = le.estimate_legacy_export(db, ["w"], window)["tables"][0]
        assert (plan["window_row_count"], plan["unplaced_rows"], plan["row_count"]) == (len(ids), unplaced, 7), unit

    assert le.build_time_window("ts_s", "s", T0, T1).build_bounds() == (1789718820, 1790116829)
    for args, message in (
        (("ts_s", "s", "2026-09-18T08:07:00.5Z", T1), "whole number of s"),
        (("ts_s", "ms", T1, T0), "empty"),
        (("ts_s", "minutes", T0, T1), "unit"),
        (("ts_s", "s", "2026-09-18T08:07:00", T1), "Z or"),
    ):
        with pytest.raises(le.LegacyExportError, match=message):
            le.build_time_window(*args)
    with pytest.raises(le.LegacyExportError, match="no column"):
        le.create_legacy_export(db, "w", tmp_path / "out", preflight=PREFLIGHT, window=le.build_time_window("nope", "s", T0, T1), free_space=plenty)


# ---------------------------------------------------------------- order


def test_rows_follow_the_primary_key_or_the_rowid_without_a_temporary_sort(tmp_path):
    db = tmp_path / "order.sqlite3"
    build_db(db, "CREATE TABLE c (a TEXT, b INTEGER, v TEXT, PRIMARY KEY (a, b))", [("b", 2, "x"), ("a", 10, "y"), ("b", 1, "z"), ("a", 9, "w")])
    build_db(db, "CREATE TABLE n (v TEXT)", [("z",), ("a",), ("m",)])
    build_db(db, "CREATE TABLE k (key TEXT PRIMARY KEY, v INTEGER)", [("zz", 1), ("aa", 2), ("mm", 3)])

    expected = {
        "c": ({"a": ["a", "a", "b", "b"], "b": [9, 10, 1, 2], "v": ["w", "y", "z", "x"]}, "primary_key", ["a", 9], ["b", 2]),
        "n": ({"v": ["z", "a", "m"]}, "rowid", [1], [3]),
        "k": ({"key": ["aa", "mm", "zz"], "v": [2, 3, 1]}, "primary_key", ["aa"], ["zz"]),
    }
    for table, (rows, kind, key_min, key_max) in expected.items():
        result = le.create_legacy_export(db, table, tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)
        order = result.manifest["order_key"]
        assert read_export(result).to_pydict() == rows, table
        assert (order["kind"], result.manifest["key_min"], result.manifest["key_max"]) == (kind, key_min, key_max), table
        assert order["access"] != "planner+temp_sort", table
    with pytest.raises(le.LegacyExportError, match="does not exist"):
        le.create_legacy_export(db, "missing", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)


# ---------------------------------------------------------------- parts · end-of-stream marker


def test_every_part_ends_with_its_end_of_stream_marker_and_the_split_keeps_the_hash(tmp_path):
    db = build_db(tmp_path / "p.sqlite3", "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT, x REAL)", [(i, f"v{i}", i / 7) for i in range(1, 101)])
    single = le.create_legacy_export(db, "t", tmp_path / "one", preflight=PREFLIGHT, free_space=plenty)
    split = le.create_legacy_export(db, "t", tmp_path / "many", preflight=PREFLIGHT, free_space=plenty, batch_rows=16, part_bytes=1)

    parts = split.manifest["parts"]
    assert [part["file"] for part in parts] == [f"part-{index:05d}.arrows" for index in range(7)]
    assert sum(part["rows"] for part in parts) == 100
    for part in parts:
        data = (split.job_dir / part["file"]).read_bytes()
        assert data[-8:] == b"\xff\xff\xff\xff\x00\x00\x00\x00"
        assert (len(data), hashlib.sha256(data).hexdigest()) == (part["bytes"], part["sha256"])
    assert split.manifest["logical_hash"] == single.manifest["logical_hash"]
    assert split.manifest["job_id"] == single.manifest["job_id"]

    # crypto-store compute_seal acceptance: a stream cut before its marker (even when the last value's bytes
    # look like the marker) or followed by stray bytes is rejected, never hashed.
    schema = pa.schema([("i", pa.int64())])
    path = tmp_path / "eos.arrows"
    with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_stream(sink, schema) as writer:
        writer.write_batch(pa.record_batch([pa.array([4294967295], pa.int64())], schema=schema))
    data = path.read_bytes()
    assert le.compute_ipc_logical_hash([path])["rows"] == 1
    for name, broken, message in (("cut", data[:-8], "without its end-of-stream marker"), ("tail", data + b"\x00", "after the end-of-stream marker")):
        (tmp_path / name).write_bytes(broken)
        assert broken[-8:] == b"\xff\xff\xff\xff\x00\x00\x00\x00" or name == "tail"
        with pytest.raises(le.LegacyExportError, match=message):
            le.compute_ipc_logical_hash([tmp_path / name])


# ---------------------------------------------------------------- read snapshot: WAL content · change detection · consistency


def open_wal_writer(db):
    """A writer holding the database in WAL mode with automatic checkpoints off (commits stay in the WAL)."""
    writer = sqlite3.connect(db)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    writer.execute("CREATE INDEX t_v ON t(v)")
    writer.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"v{i}") for i in range(1, 201)])
    writer.commit()
    return writer


def source_files(directory):
    """Every file next to the source except SQLite's -shm lock/index file."""
    return {name: entry for name, entry in snapshot(directory).items() if not name.endswith("-shm")}


def test_commits_only_in_the_wal_are_exported_from_a_read_only_snapshot(tmp_path):
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    db = source_dir / "wal.sqlite3"
    writer = open_wal_writer(db)
    try:
        # The database file alone does not even hold the table: every commit is still in the WAL.
        file_only = sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        assert file_only.execute("SELECT count(*) FROM sqlite_master WHERE name = 't'").fetchone()[0] == 0
        file_only.close()
        state = le.evaluate_wal_state(db)
        assert (state["read_mode"], state["pages_only_in_wal"] > 0) == ("wal_snapshot", True)
        assert state["reason"].startswith("WAL snapshot read (mode=ro)")

        before = source_files(source_dir)
        result = le.create_legacy_export(db, "t", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)
        manifest = result.manifest
        assert source_files(source_dir) == before
        assert read_export(result).column("id").to_pylist() == list(range(1, 201))
        assert (manifest["source"]["read_mode"], manifest["source"]["open_uri"].endswith("?mode=ro")) == ("wal_snapshot", True)
        assert (manifest["source"]["db"]["sha256"], manifest["source"]["wal"]["sha256"]) == (before["wal.sqlite3"][2], before["wal.sqlite3-wal"][2])
        assert (manifest["source"]["wal"]["bytes"], manifest["source"]["wal"]["mtime_ns"]) == before["wal.sqlite3-wal"][:2]
        assert manifest["source"]["shm"]["bytes"] > 0
        assert manifest["consistency"] == {"ok": True, "table_rows": 200, "index_rows": {"t_v": 200}, "integrity_check": ["ok"]}
        plan = le.estimate_legacy_export(db, ["t"])
        assert (plan["source"]["read_mode"], plan["source"]["unchanged"], plan["tables"][0]["row_count"]) == ("wal_snapshot", True, 200)

        # Once a checkpoint empties the WAL the same rows are read with immutable=1: same logical hash.
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert le.evaluate_wal_state(db)["read_mode"] == "immutable"
        checkpointed = le.create_legacy_export(db, "t", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)
        assert checkpointed.manifest["source"]["read_mode"] == "immutable"
        assert checkpointed.manifest["logical_hash"] == manifest["logical_hash"]
        assert checkpointed.job_dir != result.job_dir
    finally:
        writer.close()


def test_a_source_change_during_the_snapshot_aborts_and_leaves_no_output(tmp_path):
    db = tmp_path / "busy.sqlite3"
    writer = open_wal_writer(db)
    try:

        def commit_while_exporting(_path):  # called inside the read snapshot, before the first byte is written
            writer.execute("INSERT INTO t VALUES (1000, 'late')")
            writer.commit()
            return 1 << 62

        with pytest.raises(le.SourceNotQuiescentError, match="changed during the export"):
            le.create_legacy_export(db, "t", tmp_path / "out", preflight=PREFLIGHT, free_space=commit_while_exporting)
        assert list((tmp_path / "out").iterdir()) == []
    finally:
        writer.close()


def test_an_index_that_disagrees_with_its_table_refuses_the_export(tmp_path):
    db = tmp_path / "torn.sqlite3"
    connection = sqlite3.connect(db)
    for table, rows in (("t1", 5), ("t2", 3)):
        connection.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, a TEXT)")
        connection.execute(f"CREATE INDEX i_{table} ON {table}(a)")
        connection.executemany(f"INSERT INTO {table} VALUES (?, ?)", [(i, f"{table}-{i}") for i in range(rows)])
    connection.commit()
    # Point t1's index at t2's index b-tree: 3 index entries for 5 table rows, like a torn file.
    root = connection.execute("SELECT rootpage FROM sqlite_master WHERE name = 'i_t2'").fetchone()[0]
    connection.execute("PRAGMA writable_schema = ON")
    connection.execute("UPDATE sqlite_master SET rootpage = ? WHERE name = 'i_t1'", (root,))
    connection.commit()
    connection.close()

    with pytest.raises(le.InconsistentSourceError, match="i_t1"):
        le.create_legacy_export(db, "t1", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)
    assert not (tmp_path / "out").exists()
    consistency = le.estimate_legacy_export(db, ["t1"])["tables"][0]["consistency"]
    assert (consistency["ok"], consistency["table_rows"], consistency["index_rows"]) == (False, 5, {"i_t1": 3})
    assert "wrong # of entries in index i_t1" in consistency["integrity_check"]


def test_a_state_table_without_a_window_is_a_full_copy_with_its_reason(tmp_path):
    rows = [("r2", "open", 1.5), ("r1", "closed", None), ("r3", "expired", 0.25)]
    db = build_db(tmp_path / "state.sqlite3", "CREATE TABLE risk_reservations (reservation_id TEXT PRIMARY KEY, state TEXT, risk_cash REAL)", rows)
    result = le.create_legacy_export(db, "risk_reservations", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty)
    manifest = result.manifest
    assert (manifest["window"], manifest["window_reason"], manifest["row_count"]) == (None, "state table without time column", 3)
    assert read_export(result).column("reservation_id").to_pylist() == ["r1", "r2", "r3"]
    other = le.create_legacy_export(db, "risk_reservations", tmp_path / "other", preflight=PREFLIGHT, free_space=plenty, full_table_reason="C10-16 full table copy")
    assert (other.manifest["window_reason"], other.manifest["logical_hash"]) == ("C10-16 full table copy", manifest["logical_hash"])
    windowed = le.create_legacy_export(db, "risk_reservations", tmp_path / "out", preflight=PREFLIGHT, free_space=plenty, window=le.build_time_window("state", "iso", T0, T1))
    assert (windowed.manifest["window_reason"], windowed.manifest["row_count"], windowed.manifest["window"]["unplaced_rows"]) == (None, 0, 3)


# ---------------------------------------------------------------- StorageBudget preflight


def test_preflight_refuses_one_byte_below_the_requirement_and_writes_nothing(tmp_path):
    policy = tmp_path / "policy.toml"
    policy.write_text('[preflight]\nmin_free = "10GB"\nwrite_multiplier = "1.5"\n', encoding="utf-8")
    assert le.load_preflight(policy) == PREFLIGHT
    assert le.compute_required_free_bytes(PREFLIGHT, 8 << 30) == 12 << 30
    assert le.compute_required_free_bytes(PREFLIGHT, 1 << 30) == 10 << 30
    assert le.compute_required_free_bytes(le.Preflight(0, 1500), 1) == 2
    for body, message in (('min_free = "10XB"\nwrite_multiplier = "1.5"', "byte size"), ('min_free = "10GB"\nwrite_multiplier = "1.5555"', "3 fraction"), ('min_free = "1GB"', "preflight")):
        policy.write_text(f"[preflight]\n{body}\n", encoding="utf-8")
        with pytest.raises(le.LegacyExportError, match=message):
            le.load_preflight(policy)

    db = build_db(tmp_path / "b.sqlite3", "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)", [(1, "a"), (2, "b")])
    passed = le.create_legacy_export(db, "t", tmp_path / "exact", preflight=PREFLIGHT, free_space=lambda _path: 10 << 30)
    budget = passed.manifest["preflight"]
    assert (budget["required_free_bytes"], budget["available_bytes"]) == (10 << 30, 10 << 30)
    with pytest.raises(le.InsufficientSpaceError):
        le.create_legacy_export(db, "t", tmp_path / "low", preflight=PREFLIGHT, free_space=lambda _path: (10 << 30) - 1)
    assert not (tmp_path / "low").exists()

    multiplier_only = le.Preflight(0, 1500)
    required = -(-budget["planned_write_bytes"] * 1500 // 1000)
    with pytest.raises(le.InsufficientSpaceError):
        le.create_legacy_export(db, "t", tmp_path / "low2", preflight=multiplier_only, free_space=lambda _path: required - 1)
    assert not (tmp_path / "low2").exists()
    assert le.create_legacy_export(db, "t", tmp_path / "exact2", preflight=multiplier_only, free_space=lambda _path: required).manifest["preflight"]["required_free_bytes"] == required


# ---------------------------------------------------------------- CLI (register)


def test_cli_plan_and_export_through_register(tmp_path, capsys):
    t0 = le.parse_utc_instant_us(T0)
    db = build_db(tmp_path / "c.sqlite3", "CREATE TABLE t (id INTEGER PRIMARY KEY, ts_us INTEGER)", [(1, t0 - 1), (2, t0), (3, t0 + 1)])
    policy = tmp_path / "policy.toml"
    policy.write_text('[preflight]\nmin_free = "0B"\nwrite_multiplier = "1.5"\n', encoding="utf-8")
    parser = argparse.ArgumentParser(prog="crypto_etl")
    le.register(parser.add_subparsers(dest="command", required=True))
    window = ["--window-column", "ts_us", "--unit", "us", "--t0", T0, "--t1", T1]

    args = parser.parse_args(["legacy-export", "plan", "--db", str(db), "--table", "t", *window])
    assert args.func(args) == 0
    plan = json.loads(capsys.readouterr().out)
    assert (plan["tables"][0]["row_count"], plan["tables"][0]["window_row_count"], plan["tables"][0]["consistency"]["ok"]) == (3, 2, True)
    assert (plan["source"]["read_mode"], plan["source"]["unchanged"]) == ("immutable", True)

    args = parser.parse_args(["legacy-export", "export", "--db", str(db), "--table", "t", "--out-dir", str(tmp_path / "out"), "--policy", str(policy), *window])
    assert args.func(args) == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["row_count"], summary["parts"], summary["reused"]) == (2, ["part-00000.arrows"], False)
    assert (tmp_path / "out" / summary["job_id"] / le.EXPORT_MANIFEST_FILE).is_file()

    args = parser.parse_args(["legacy-export", "export", "--db", str(db), "--table", "t", "--out-dir", str(tmp_path / "out"), "--policy", str(policy)])
    assert args.func(args) == 0
    full = json.loads(capsys.readouterr().out)
    assert (full["row_count"], full["window_reason"], full["read_mode"], full["consistency_ok"]) == (3, le.FULL_TABLE_REASON, "immutable", True)

    args = parser.parse_args(["legacy-export", "export", "--db", str(db), "--table", "t", "--out-dir", str(tmp_path / "out"), "--policy", str(policy), "--window-column", "ts_us"])
    assert args.func(args) == 1
    assert "go together" in capsys.readouterr().err


def test_crypto_etl_entry_point_dispatches_legacy_export(tmp_path, capsys):
    from crypto_etl.__main__ import build_parser, main

    db = build_db(tmp_path / "e.sqlite3", "CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)", [(1, "a"), (2, "b")])
    assert "legacy-export" in build_parser().format_help()
    assert main(["legacy-export", "plan", "--db", str(db), "--table", "t"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert (plan["tables"][0]["row_count"], plan["source"]["read_mode"]) == (2, "immutable")
