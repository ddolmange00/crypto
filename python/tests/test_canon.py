"""Python ↔ Rust canonical encoding parity (goldens copied from rust/crypto-domain/src/canonical.rs tests)."""

import pytest

from crypto_contracts.canon import (
    CanonicalError,
    bytes_value,
    encode_canonical,
    f64_bits_value,
    i128_value,
    parse_u64_id,
    tagged_hash,
    TaggedHasher,
    u64_id_value,
)

TEST_TAG = "crypto.v3.test.v1"


def test_matches_rust_golden_bytes_and_tagged_hash():
    value = {
        "b": 1,
        "a": {"d": True, "c": None},
        "A": "x",
        "\u00e9": [-(2**63), 'q"\\n\t\x01\x7f\u00e9'],
        "z": "y",
    }
    data = encode_canonical(value)
    assert data.hex() == (
        "7b2241223a2278222c2261223a7b2263223a6e756c6c2c2264223a747275657d2c2262223a312c227a"
        "223a2279222c22c3a9223a5b2d393232333337323033363835343737353830382c22715c225c5c6e5c"
        "745c75303030317fc3a9225d7d"
    )
    assert tagged_hash(TEST_TAG, data).hex() == "a599090311d18b529d46fb347790aa2c414c51857238bb44288a2165cd77fdd8"


def test_tagged_hash_golden_and_incremental():
    assert tagged_hash(TEST_TAG, b"abc").hex() == "ba089458037dc5fb52c65fc73ee3eb3882d72ea734550e680865d3c3fe8a2e22"
    hasher = TaggedHasher(TEST_TAG)
    hasher.update(b"a")
    hasher.update(b"bc")
    assert hasher.digest() == tagged_hash(TEST_TAG, b"abc")
    assert tagged_hash("crypto.v3.other.v1", b"abc") != tagged_hash(TEST_TAG, b"abc")


def test_float_and_out_of_range_integers_are_rejected_with_path():
    with pytest.raises(CanonicalError, match=r"\$\.a\[1\]"):
        encode_canonical({"a": [1, 2.5]})
    with pytest.raises(CanonicalError, match=r"\$\.n"):
        encode_canonical({"n": 2**63})
    assert encode_canonical(2**63 - 1) == b"9223372036854775807"
    assert encode_canonical(-(2**63)) == b"-9223372036854775808"
    with pytest.raises(CanonicalError):
        encode_canonical({1: "non-string key"})


def test_archive_row_extensions_match_rust():
    out = encode_canonical(f64_bits_value(1.0)) + encode_canonical(f64_bits_value(-0.0)) + encode_canonical(bytes_value(b"\x00\xab\xff"))
    assert out == b'{"f64b":"3ff0000000000000"}{"f64b":"8000000000000000"}{"hex":"00abff"}'
    assert encode_canonical(i128_value(-(2**127))) == b'{"i128":"-170141183460469231731687303715884105728"}'
    with pytest.raises(CanonicalError):
        i128_value(2**127)


def test_u64_ids_are_sixteen_lowercase_hex_digits():
    """Every ``u64_id!`` value on the wire (lead decision 2026-09-27): fixed width, full u64 range."""
    assert u64_id_value(42) == "000000000000002a"
    big = 0xFEDCBA9876543210
    assert big > 2**63 - 1
    assert u64_id_value(big) == "fedcba9876543210"
    assert parse_u64_id("fedcba9876543210") == big
    assert encode_canonical({"card_id": u64_id_value(big)}) == b'{"card_id":"fedcba9876543210"}'
    for bad in ("2a", "000000000000002A", "0x0000000000002a", "000000000000002g"):
        with pytest.raises(CanonicalError):
            parse_u64_id(bad)
    for bad in (-1, 2**64, True):
        with pytest.raises(CanonicalError):
            u64_id_value(bad)
