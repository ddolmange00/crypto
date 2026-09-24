"""arrow_compat gate, Python side (ARCHITECTURE.md §10-5, PLAN C20-09).

``tests/v3/golden/arrow_compat/`` holds the pyarrow 25.0.1 IPC streams (plain and ZSTD bodies)
covering every allowed Arrow type, and the copies arrow-rs 59.3.0 wrote from them
(``rust_copy.arrows`` IPC stream, ``rust_copy.parquet`` ZSTD Parquet — pinned byte for byte by
``rust/crypto-store/tests/lake/arrow_compat.rs``). pyarrow must read the Rust copies back equal to
the original: same schema (types, zone, nullability), same values, same Float64 bit patterns.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

GOLDEN = Path(__file__).resolve().parents[2] / "tests" / "v3" / "golden" / "arrow_compat"

ALLOWED_TYPES = [
    ("c_int8", pa.int8()),
    ("c_int16", pa.int16()),
    ("c_int32", pa.int32()),
    ("c_int64", pa.int64()),
    ("c_bool", pa.bool_()),
    ("c_utf8", pa.string()),
    ("c_binary", pa.binary()),
    ("c_fixed_size_binary", pa.binary(32)),
    ("c_timestamp_us_utc", pa.timestamp("us", tz="UTC")),
    ("c_decimal128", pa.decimal128(38, 8)),
    ("ratio_f64", pa.float64()),
]


def _read_stream(name: str) -> pa.Table:
    with pa.OSFile(str(GOLDEN / name), "rb") as source:
        return pa.ipc.open_stream(source).read_all()


def _float_bits(table: pa.Table) -> list[str | None]:
    return [
        None if value is None else struct.pack(">d", value).hex()
        for value in table.column("ratio_f64").to_pylist()
    ]


def _assert_same(copy: pa.Table, original: pa.Table) -> None:
    assert [(f.name, f.type, f.nullable) for f in copy.schema] == [
        (f.name, f.type, f.nullable) for f in original.schema
    ]
    assert copy.equals(original)
    assert _float_bits(copy) == _float_bits(original)


def test_golden_covers_every_allowed_type() -> None:
    original = _read_stream("pyarrow_allowed_types.arrows")
    assert [(f.name, f.type) for f in original.schema] == ALLOWED_TYPES
    assert all(f.nullable for f in original.schema)
    assert original.num_rows == 4
    assert all(original.column(name).null_count == 1 for name, _ in ALLOWED_TYPES)


def test_zstd_body_golden_equals_the_plain_stream() -> None:
    _assert_same(_read_stream("pyarrow_allowed_types.zstd.arrows"), _read_stream("pyarrow_allowed_types.arrows"))


def test_rust_ipc_copy_reads_back_equal() -> None:
    _assert_same(_read_stream("rust_copy.arrows"), _read_stream("pyarrow_allowed_types.arrows"))


def test_rust_parquet_copy_reads_back_equal() -> None:
    copy = pq.read_table(GOLDEN / "rust_copy.parquet")
    _assert_same(copy, _read_stream("pyarrow_allowed_types.arrows"))
    metadata = pq.ParquetFile(GOLDEN / "rust_copy.parquet").metadata
    compressions = {
        metadata.row_group(0).column(index).compression for index in range(metadata.num_columns)
    }
    assert compressions == {"ZSTD"}
