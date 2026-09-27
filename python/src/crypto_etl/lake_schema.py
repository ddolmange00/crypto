"""H1 lake contracts as the Python staging side reads them (PLAN I21 C20-02, ARCHITECTURE.md §10-5).

The JSON files under ``rust/crypto-domain/schemas/lake/`` are the SSOT: column names, Arrow types,
nullability, interval, empty-interval semantics and the staging-job / manifest document schemas are
read from them at run time, never copied into code. ``lake_schema_sha256`` = SHA-256 of the schema
file bytes (the value ``crypto-runtime lake ingest`` compares with the file it validates against).

:func:`validate_document` checks a JSON document against the subset of JSON Schema those files use
(``type`` · ``required`` · ``additionalProperties: false`` · ``properties`` · ``items`` · ``enum`` ·
``const`` · ``pattern`` (search semantics) · ``minimum`` · ``minItems``); every other keyword is
documentation there and is not interpreted.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import pyarrow as pa

SCHEMA_DIR = Path("rust/crypto-domain/schemas/lake")
TABLE_FILES = {
    "bars_1m": "bar_ohlcv.v1.json",
    "mark_1m": "mark_ohlc.v1.json",
    "trades_1m": "agg_trade_flow.v1.json",
    "open_interest_1m": "open_interest.v1.json",
    "premium_1m": "premium_index.v1.json",
    "funding_1m": "funding_rate.v1.json",
    "positioning_1m": "positioning.v1.json",
    "open_interest_hist_1m": "open_interest_hist.v1.json",
    "hl_asset_ctx_1m": "hl_asset_ctx.v1.json",
}
STAGING_JOB_FILE = "staging_job.v1.json"
MANIFEST_FILE = "manifest.v1.json"
DECIMAL_38_8 = pa.decimal128(38, 8)
#: Arrow type labels of the lake column declarations (ARCHITECTURE.md §10-5 allow-list subset).
ARROW_TYPES: Mapping[str, pa.DataType] = {
    "timestamp_us_utc": pa.timestamp("us", tz="UTC"),
    "int32": pa.int32(),
    "int64": pa.int64(),
    "decimal128_38_8": DECIMAL_38_8,
    "utf8": pa.string(),
}
#: DuckDB spelling of the same labels (typed empty VIEW bodies in the catalog).
DUCKDB_TYPES: Mapping[str, str] = {
    "timestamp_us_utc": "TIMESTAMPTZ",
    "int32": "INTEGER",
    "int64": "BIGINT",
    "decimal128_38_8": "DECIMAL(38, 8)",
    "utf8": "VARCHAR",
}
_JSON_TYPES = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: type(value) is int,
    "boolean": lambda value: isinstance(value, bool),
    "null": lambda value: value is None,
}


class LakeContractError(Exception):
    """A lake contract file is missing, unreadable or declares something this reader does not support."""


@dataclass(frozen=True)
class LakeColumn:
    name: str
    arrow: str
    nullable: bool


@dataclass(frozen=True)
class LakeTable:
    """One lake table contract (``bar_ohlcv.v1`` / ``mark_ohlc.v1``) with the sha256 of its file bytes."""

    path: Path
    sha256: str
    schema_name: str
    stream: str
    registry_stream: str
    tf: str
    interval_us: int
    label_semantics: str
    empty_interval_semantics: Mapping[str, str]
    venues: tuple[str, ...]
    columns: tuple[LakeColumn, ...]

    def build_arrow_schema(self) -> pa.Schema:
        """Arrow schema = the declared columns exactly (order, types, nullability)."""
        return pa.schema([pa.field(column.name, ARROW_TYPES[column.arrow], nullable=column.nullable) for column in self.columns])

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns)


def compute_bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_json_file(path: Path) -> tuple[bytes, Any]:
    """(raw bytes, parsed JSON) of a contract file; any read or parse problem is a ``LakeContractError``."""
    try:
        raw = path.read_bytes()
        return raw, json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LakeContractError(f"{path}: {error}") from error


def load_json_schema(root: Path, file_name: str) -> dict[str, Any]:
    """A document schema of the lake directory (``staging_job.v1.json`` / ``manifest.v1.json``)."""
    _, schema = load_json_file(root / SCHEMA_DIR / file_name)
    if not isinstance(schema, dict):
        raise LakeContractError(f"{file_name}: not a JSON object")
    return schema


def load_lake_table(root: Path, stream: str) -> LakeTable:
    """The table contract of ``stream`` (``bars_1m`` / ``mark_1m``) read from ``root``/SCHEMA_DIR."""
    if stream not in TABLE_FILES:
        raise LakeContractError(f"stream {stream!r} is not one of {sorted(TABLE_FILES)}")
    path = root / SCHEMA_DIR / TABLE_FILES[stream]
    raw, document = load_json_file(path)
    try:
        table = document["table"]
        columns = tuple(LakeColumn(item["name"], item["arrow"], item["nullable"]) for item in document["columns"])
        contract = LakeTable(
            path=path,
            sha256=compute_bytes_sha256(raw),
            schema_name=document["schema"],
            stream=table["stream"],
            registry_stream=table["registry_stream"],
            tf=table["tf"],
            interval_us=table["interval_us"],
            label_semantics=table["label_semantics"],
            empty_interval_semantics=dict(table["empty_interval_semantics"]),
            venues=tuple(table["venues"]),
            columns=columns,
        )
    except (KeyError, TypeError) as error:
        raise LakeContractError(f"{path}: missing or malformed field {error!r}") from error
    unknown = sorted({column.arrow for column in columns} - set(ARROW_TYPES))
    if unknown:
        raise LakeContractError(f"{path}: arrow type labels {unknown} are not supported by the staging writer")
    if contract.stream != stream or type(contract.interval_us) is not int or contract.interval_us <= 0:
        raise LakeContractError(f"{path}: table.stream {contract.stream!r} / interval_us {contract.interval_us!r} do not fit {stream}")
    return contract


# ---------------------------------------------------------------- JSON Schema subset


def validate_document(document: Any, schema: Mapping[str, Any], where: str = "$") -> list[str]:
    """Problems of ``document`` under ``schema`` (empty list = valid), JSONPath-like locations."""
    problems: list[str] = []
    _validate_node(document, schema, where, problems)
    return problems


def _validate_node(value: Any, schema: Mapping[str, Any], where: str, problems: list[str]) -> None:
    declared = schema.get("type")
    if declared is not None:
        names = [declared] if isinstance(declared, str) else list(declared)
        if not any(_JSON_TYPES[name](value) for name in names):
            problems.append(f"{where}: {type(value).__name__} is not {'|'.join(names)}")
            return
    if "const" in schema and value != schema["const"]:
        problems.append(f"{where}: {value!r} is not the constant {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{where}: {value!r} is not one of {schema['enum']}")
    if isinstance(value, str) and "pattern" in schema and re.search(schema["pattern"], value) is None:
        problems.append(f"{where}: {value!r} does not match {schema['pattern']}")
    if type(value) is int and "minimum" in schema and value < schema["minimum"]:
        problems.append(f"{where}: {value} < minimum {schema['minimum']}")
    if isinstance(value, dict):
        _validate_object(value, schema, where, problems)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            problems.append(f"{where}: {len(value)} items < minItems {schema['minItems']}")
        if "items" in schema:
            for index, item in enumerate(value):
                _validate_node(item, schema["items"], f"{where}[{index}]", problems)


def _validate_object(value: Mapping[str, Any], schema: Mapping[str, Any], where: str, problems: list[str]) -> None:
    properties = schema.get("properties", {})
    for key in schema.get("required", ()):
        if key not in value:
            problems.append(f"{where}: missing required key {key!r}")
    if schema.get("additionalProperties") is False:
        extra = sorted(set(value) - set(properties))
        if extra:
            problems.append(f"{where}: keys {extra} are not allowed")
    for key, item in value.items():
        if key in properties:
            _validate_node(item, properties[key], f"{where}.{key}", problems)


def build_decimal_array(values: Sequence[int | None]) -> pa.Array:
    """Decimal128(38, 8) from e8 integers, bit-exact (16-byte little-endian two's complement per value)."""
    count = len(values)
    data, validity, nulls = bytearray(16 * count), bytearray((count + 7) // 8), 0
    for index, value in enumerate(values):
        if value is None:
            nulls += 1
            continue
        data[16 * index : 16 * index + 16] = value.to_bytes(16, "little", signed=True)
        validity[index >> 3] |= 1 << (index & 7)
    bitmap = None if nulls == 0 else pa.py_buffer(bytes(validity))
    return pa.Array.from_buffers(DECIMAL_38_8, count, [bitmap, pa.py_buffer(bytes(data))], null_count=nulls)
