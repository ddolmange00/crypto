"""Writes the arrow_compat golden Arrow IPC streams with pyarrow (ARCHITECTURE.md §10-5).

One column per allowed Arrow type (Int8/16/32/64, Boolean, Utf8, Binary, FixedSizeBinary(32),
Timestamp(µs, "UTC"), Decimal128(38, 8), Float64 for a ``*_f64`` column), four rows with edge
values and one null per column. Two files with identical content: an uncompressed stream and a
stream whose record-batch bodies are ZSTD-compressed (allowed for staging, staging_job.v1.json).

Run from the repository root with the project venv (pyarrow pinned at 25.0.1, ARCHITECTURE.md §10-4):

    python/.venv/Scripts/python.exe tests/v3/golden/arrow_compat/generate_pyarrow_golden.py

The Rust side (``rust/crypto-store/tests/lake/arrow_compat.rs``) reads these files; its copies are
read back by ``python/tests/test_arrow_compat.py``.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pyarrow as pa

HERE = Path(__file__).resolve().parent
EXPECTED_PYARROW = "25.0.1"
PLAIN = HERE / "pyarrow_allowed_types.arrows"
ZSTD = HERE / "pyarrow_allowed_types.zstd.arrows"
# Literals, not negation: Decimal arithmetic rounds to the 28-digit default context.
DECIMAL_MAX = Decimal("999999999999999999999999999999.99999999")
DECIMAL_MIN = Decimal("-999999999999999999999999999999.99999999")


def build_table() -> pa.Table:
    columns = [
        ("c_int8", pa.int8(), [-128, 127, None, 0]),
        ("c_int16", pa.int16(), [-32768, 32767, 7, None]),
        ("c_int32", pa.int32(), [-2147483648, 2147483647, None, 1]),
        ("c_int64", pa.int64(), [-(2**63), 2**63 - 1, 1726963200000000, None]),
        ("c_bool", pa.bool_(), [True, False, None, True]),
        ("c_utf8", pa.string(), ["", "BTC", "é漢字\n\"q\"\\", None]),
        ("c_binary", pa.binary(), [b"", b"\x00\xff", None, b"xyz"]),
        ("c_fixed_size_binary", pa.binary(32), [bytes(range(32)), b"\xff" * 32, None, bytes(32)]),
        ("c_timestamp_us_utc", pa.timestamp("us", tz="UTC"), [0, 1726963200000000, -1, None]),
        ("c_decimal128", pa.decimal128(38, 8), [DECIMAL_MAX, DECIMAL_MIN, Decimal("0.00000001"), None]),
        ("ratio_f64", pa.float64(), [-0.0, 1.5, 5e-324, None]),
    ]
    schema = pa.schema([pa.field(name, data_type, nullable=True) for name, data_type, _ in columns])
    arrays = [pa.array(values, type=data_type) for _, data_type, values in columns]
    return pa.Table.from_arrays(arrays, schema=schema)


def write_stream(path: Path, table: pa.Table, compression: str | None) -> None:
    options = pa.ipc.IpcWriteOptions(compression=compression)
    with pa.OSFile(str(path), "wb") as sink:
        with pa.ipc.new_stream(sink, table.schema, options=options) as writer:
            writer.write_table(table)


def main() -> int:
    if pa.__version__ != EXPECTED_PYARROW:
        print(f"pyarrow {pa.__version__} is not the pinned {EXPECTED_PYARROW}", file=sys.stderr)
        return 1
    table = build_table()
    write_stream(PLAIN, table, None)
    write_stream(ZSTD, table, "zstd")
    print(f"wrote {PLAIN.name} and {ZSTD.name} with pyarrow {pa.__version__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
