"""Canonical JSON and tagged SHA-256 (ARCHITECTURE.md §5-6).

Byte-identical to ``rust/crypto-domain/src/canonical.rs`` (golden tests on both sides):

- ``encode_canonical(value)``: dict (str keys only) / list / str / int (i64 range) / bool / None.
  Keys sorted by code point (= Rust UTF-8 byte order), separators ``,`` ``:`` without spaces,
  UTF-8, ``ensure_ascii=False``. A float anywhere, an int outside i64 or a non-str key raises
  ``CanonicalError`` with a JSONPath-like locator.
- i128 values use ``{"i128": "<decimal>"}`` (``i128_value``).
- ``u64`` ids (every Rust ``u64_id!`` type: level, track, touch, card, campaign, approval, episode,
  revision …) are exactly 16 lowercase hex digits (``u64_id_value`` / ``parse_u64_id``; lead decision
  2026-09-27): digest-derived ids use the full u64 range, which canonical integers (i64) cannot.
- Archive row extension ``crypto.v3.archive.row.v1`` (archive rows only, never fingerprints or
  config hashes): f64 = ``{"f64b": "<16 lowercase hex of the IEEE-754 bits>"}`` (``f64_bits_value``),
  binary = ``{"hex": "<lowercase hex>"}`` (``bytes_value``).
- ``tagged_hash(tag, data) = SHA-256(tag ‖ 0x00 ‖ data)``; tags never contain 0x00.
"""

from __future__ import annotations

import hashlib
import json
import struct
from typing import Any

ARCHIVE_ROW_ENCODING_VERSION = "crypto.v3.archive.row.v1"

I64_MIN = -(2**63)
I64_MAX = 2**63 - 1
I128_MIN = -(2**127)
I128_MAX = 2**127 - 1


class CanonicalError(ValueError):
    """A value outside the canonical subset."""


def _validate(value: Any, path: str) -> None:
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        if not I64_MIN <= value <= I64_MAX:
            raise CanonicalError(f"integer at `{path}` is outside the i64 range (ARCHITECTURE.md §5-6)")
        return
    if isinstance(value, float):
        raise CanonicalError(f"float at `{path}` is not allowed in canonical JSON (ARCHITECTURE.md §5-6)")
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalError(f"non-string key {key!r} at `{path}`")
            _validate(item, f"{path}.{key}")
        return
    raise CanonicalError(f"unsupported type {type(value).__name__} at `{path}`")


def encode_canonical(value: Any) -> bytes:
    """Canonical bytes of ``value`` (see module docs)."""
    _validate(value, "$")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def i128_value(value: int) -> dict[str, str]:
    """``{"i128": "<decimal>"}`` for an integer in the i128 range."""
    if isinstance(value, bool) or not isinstance(value, int) or not I128_MIN <= value <= I128_MAX:
        raise CanonicalError(f"{value!r} is not an i128")
    return {"i128": str(value)}


U64_MAX = 2**64 - 1
_HEX_DIGITS = frozenset("0123456789abcdef")


def u64_id_value(value: int) -> str:
    """A ``u64`` id in its wire form: 16 lowercase hex digits (``42`` -> ``"000000000000002a"``)."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= U64_MAX:
        raise CanonicalError(f"{value!r} is not a u64 id")
    return format(value, "016x")


def parse_u64_id(text: str) -> int:
    """Inverse of ``u64_id_value``: exactly 16 lowercase hex digits."""
    if not isinstance(text, str) or len(text) != 16 or not set(text) <= _HEX_DIGITS:
        raise CanonicalError(f"{text!r} is not 16 lowercase hex digits (u64 id)")
    return int(text, 16)


def f64_bits_value(value: float) -> dict[str, str]:
    """``{"f64b": "<16 hex>"}``: the exact IEEE-754 bit pattern (archive rows only)."""
    return {"f64b": struct.pack(">d", value).hex()}


def bytes_value(value: bytes) -> dict[str, str]:
    """``{"hex": "<lowercase hex>"}`` (archive rows only)."""
    return {"hex": bytes(value).hex()}


class TaggedHasher:
    """Incremental ``SHA-256(tag ‖ 0x00 ‖ bytes…)``."""

    def __init__(self, tag: str) -> None:
        if "\x00" in tag:
            raise CanonicalError("hash tag must not contain NUL")
        self._inner = hashlib.sha256(tag.encode("utf-8") + b"\x00")

    def update(self, data: bytes) -> None:
        self._inner.update(data)

    def digest(self) -> bytes:
        return self._inner.digest()

    def hexdigest(self) -> str:
        return self._inner.hexdigest()


def tagged_hash(tag: str, data: bytes) -> bytes:
    """``SHA-256(tag ‖ 0x00 ‖ data)`` (ARCHITECTURE.md §5-6)."""
    hasher = TaggedHasher(tag)
    hasher.update(data)
    return hasher.digest()
