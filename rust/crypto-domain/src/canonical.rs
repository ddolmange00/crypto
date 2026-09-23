//! Canonical JSON encoding and tagged SHA-256 (ARCHITECTURE.md §5-6). No IO.
//!
//! **Canonical JSON subset** (byte-identical to Python
//! `json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)`
//! after a float pre-check):
//! - object keys sorted by the byte order of their UTF-8 encoding (= Unicode code point order,
//!   the order Python `sort_keys=True` uses); separators `,` and `:` without whitespace; UTF-8;
//! - values are i64, string, bool, null, array and object only. A float anywhere is an error, an
//!   integer outside the i64 range is an error;
//! - i128 = `{"i128":"<decimal>"}` ([`encode_i128_into`]);
//! - strings escape `"`, `\` and U+0000..=U+001F only (`\b \f \n \r \t` short forms, the rest
//!   `\u00xx` in lowercase hex); every other character, U+007F included, is written as raw UTF-8.
//!
//! **Archive row encoding `crypto.v3.archive.row.v1`** ([`ARCHIVE_ROW_ENCODING_VERSION`]) extends
//! the subset for archive rows only (never for fingerprints or config hashes): a row is an object
//! `{column name: value}`, f64 = `{"f64b":"<16 lowercase hex digits of the IEEE-754 bits>"}`
//! ([`encode_f64_bits_into`]) and binary = `{"hex":"<lowercase hex>"}` ([`encode_bytes_into`]).
//!
//! **Hash**: `tagged_hash(tag, bytes) = SHA-256(tag ‖ 0x00 ‖ bytes)`; tags never contain 0x00.
use serde_json::Value;
use sha2::{Digest, Sha256};

/// Version label of the archive row encoding extension (see module docs).
pub const ARCHIVE_ROW_ENCODING_VERSION: &str = "crypto.v3.archive.row.v1";

const HEX_DIGITS: &[u8; 16] = b"0123456789abcdef";

/// A value outside the canonical subset.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum CanonicalError {
    #[error("float at `{path}` is not allowed in canonical JSON (ARCHITECTURE.md §5-6)")]
    Float { path: String },
    #[error("integer at `{path}` is outside the i64 range (ARCHITECTURE.md §5-6)")]
    IntegerOutOfRange { path: String },
}

/// Canonical bytes of `value`; `path` in the error is a JSONPath-like locator (`$.a[1]`).
pub fn encode_canonical(value: &Value) -> Result<Vec<u8>, CanonicalError> {
    let mut out = Vec::new();
    let mut path = String::from("$");
    encode_value_into(value, &mut path, &mut out)?;
    Ok(out)
}

fn encode_value_into(
    value: &Value,
    path: &mut String,
    out: &mut Vec<u8>,
) -> Result<(), CanonicalError> {
    match value {
        Value::Null => out.extend_from_slice(b"null"),
        Value::Bool(true) => out.extend_from_slice(b"true"),
        Value::Bool(false) => out.extend_from_slice(b"false"),
        Value::Number(number) => {
            if let Some(v) = number.as_i64() {
                encode_i64_into(out, v);
            } else if number.is_u64() {
                return Err(CanonicalError::IntegerOutOfRange { path: path.clone() });
            } else {
                return Err(CanonicalError::Float { path: path.clone() });
            }
        }
        Value::String(text) => encode_str_into(out, text),
        Value::Array(items) => {
            out.push(b'[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push(b',');
                }
                let parent_len = path.len();
                path.push('[');
                path.push_str(&index.to_string());
                path.push(']');
                encode_value_into(item, path, out)?;
                path.truncate(parent_len);
            }
            out.push(b']');
        }
        Value::Object(map) => {
            // Explicit sort: correct even if another crate enables serde_json `preserve_order`.
            let mut entries: Vec<(&String, &Value)> = map.iter().collect();
            entries.sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()));
            out.push(b'{');
            for (index, (key, item)) in entries.into_iter().enumerate() {
                if index > 0 {
                    out.push(b',');
                }
                encode_str_into(out, key);
                out.push(b':');
                let parent_len = path.len();
                path.push('.');
                path.push_str(key);
                encode_value_into(item, path, out)?;
                path.truncate(parent_len);
            }
            out.push(b'}');
        }
    }
    Ok(())
}

/// Appends `text` as a canonical JSON string literal.
pub fn encode_str_into(out: &mut Vec<u8>, text: &str) {
    let bytes = text.as_bytes();
    out.push(b'"');
    let mut start = 0;
    for (index, &byte) in bytes.iter().enumerate() {
        if byte >= 0x20 && byte != b'"' && byte != b'\\' {
            continue;
        }
        out.extend_from_slice(&bytes[start..index]);
        match byte {
            b'"' => out.extend_from_slice(b"\\\""),
            b'\\' => out.extend_from_slice(b"\\\\"),
            0x08 => out.extend_from_slice(b"\\b"),
            0x0c => out.extend_from_slice(b"\\f"),
            b'\n' => out.extend_from_slice(b"\\n"),
            b'\r' => out.extend_from_slice(b"\\r"),
            b'\t' => out.extend_from_slice(b"\\t"),
            control => {
                out.extend_from_slice(b"\\u00");
                out.push(HEX_DIGITS[usize::from(control >> 4)]);
                out.push(HEX_DIGITS[usize::from(control & 0x0f)]);
            }
        }
        start = index + 1;
    }
    out.extend_from_slice(&bytes[start..]);
    out.push(b'"');
}

/// Appends an i64 as a canonical JSON integer.
pub fn encode_i64_into(out: &mut Vec<u8>, value: i64) {
    if value < 0 {
        out.push(b'-');
    }
    encode_u64_digits_into(out, value.unsigned_abs());
}

/// Appends `{"i128":"<decimal>"}`.
pub fn encode_i128_into(out: &mut Vec<u8>, value: i128) {
    out.extend_from_slice(b"{\"i128\":\"");
    if value < 0 {
        out.push(b'-');
    }
    encode_u128_digits_into(out, value.unsigned_abs());
    out.extend_from_slice(b"\"}");
}

/// Appends `{"f64b":"<16 hex>"}` (archive row encoding only): the exact IEEE-754 bit pattern,
/// so -0.0, NaN payloads and subnormals survive and no float formatting is involved.
pub fn encode_f64_bits_into(out: &mut Vec<u8>, value: f64) {
    out.extend_from_slice(b"{\"f64b\":\"");
    for byte in value.to_bits().to_be_bytes() {
        push_hex_byte(out, byte);
    }
    out.extend_from_slice(b"\"}");
}

/// Appends `{"hex":"<lowercase hex>"}` (archive row encoding only).
pub fn encode_bytes_into(out: &mut Vec<u8>, bytes: &[u8]) {
    out.extend_from_slice(b"{\"hex\":\"");
    for &byte in bytes {
        push_hex_byte(out, byte);
    }
    out.extend_from_slice(b"\"}");
}

/// Lowercase hex of `bytes`.
pub fn encode_hex(bytes: &[u8]) -> String {
    let mut out = Vec::with_capacity(bytes.len() * 2);
    for &byte in bytes {
        push_hex_byte(&mut out, byte);
    }
    out.into_iter().map(char::from).collect()
}

fn push_hex_byte(out: &mut Vec<u8>, byte: u8) {
    out.push(HEX_DIGITS[usize::from(byte >> 4)]);
    out.push(HEX_DIGITS[usize::from(byte & 0x0f)]);
}

fn encode_u64_digits_into(out: &mut Vec<u8>, mut magnitude: u64) {
    let mut digits = [0u8; 20];
    let mut start = digits.len();
    loop {
        start -= 1;
        digits[start] = b'0' + (magnitude % 10) as u8;
        magnitude /= 10;
        if magnitude == 0 {
            break;
        }
    }
    out.extend_from_slice(&digits[start..]);
}

fn encode_u128_digits_into(out: &mut Vec<u8>, mut magnitude: u128) {
    let mut digits = [0u8; 39];
    let mut start = digits.len();
    loop {
        start -= 1;
        digits[start] = b'0' + (magnitude % 10) as u8;
        magnitude /= 10;
        if magnitude == 0 {
            break;
        }
    }
    out.extend_from_slice(&digits[start..]);
}

/// Incremental `SHA-256(tag ‖ 0x00 ‖ bytes…)`.
#[derive(Clone)]
pub struct TaggedHasher {
    inner: Sha256,
}

impl TaggedHasher {
    pub fn new(tag: &str) -> Self {
        let mut inner = Sha256::new();
        inner.update(tag.as_bytes());
        inner.update([0u8]);
        Self { inner }
    }

    pub fn update(&mut self, bytes: &[u8]) {
        self.inner.update(bytes);
    }

    pub fn finalize(self) -> [u8; 32] {
        self.inner.finalize().into()
    }
}

/// `SHA-256(tag ‖ 0x00 ‖ bytes)` (ARCHITECTURE.md §5-6).
pub fn tagged_hash(tag: &str, bytes: &[u8]) -> [u8; 32] {
    let mut hasher = TaggedHasher::new(tag);
    hasher.update(bytes);
    hasher.finalize()
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    const TEST_TAG: &str = "crypto.v3.test.v1";

    fn canonical_text(value: &Value) -> String {
        String::from_utf8(encode_canonical(value).unwrap()).unwrap()
    }

    #[test]
    fn keys_are_sorted_by_utf8_bytes_at_every_depth() {
        let value = json!({"b": 1, "a": {"d": true, "c": null}, "A": "x", "\u{e9}": [], "z": "y"});
        assert_eq!(
            canonical_text(&value),
            "{\"A\":\"x\",\"a\":{\"c\":null,\"d\":true},\"b\":1,\"z\":\"y\",\"\u{e9}\":[]}"
        );
    }

    #[test]
    fn matches_python_json_dumps_golden() {
        // scratch golden: json.dumps(v, sort_keys=True, separators=(",", ":"),
        // ensure_ascii=False, allow_nan=False) with Python 3, same value.
        let value = json!({
            "b": 1,
            "a": {"d": true, "c": null},
            "A": "x",
            "\u{e9}": [i64::MIN, "q\"\\n\t\u{1}\u{7f}\u{e9}"],
            "z": "y"
        });
        let bytes = encode_canonical(&value).unwrap();
        assert_eq!(
            encode_hex(&bytes),
            "7b2241223a2278222c2261223a7b2263223a6e756c6c2c2264223a747275657d2c2262223a312c227a\
             223a2279222c22c3a9223a5b2d393232333337323033363835343737353830382c22715c225c5c6e5c\
             745c75303030317fc3a9225d7d"
        );
        assert_eq!(
            encode_hex(&tagged_hash(TEST_TAG, &bytes)),
            "a599090311d18b529d46fb347790aa2c414c51857238bb44288a2165cd77fdd8"
        );
    }

    #[test]
    fn float_is_rejected_with_its_path() {
        let err = encode_canonical(&json!({"a": [1, 2.5]})).unwrap_err();
        assert_eq!(
            err,
            CanonicalError::Float {
                path: "$.a[1]".to_string()
            }
        );
        let err = encode_canonical(&json!(1.0)).unwrap_err();
        assert_eq!(
            err,
            CanonicalError::Float {
                path: "$".to_string()
            }
        );
    }

    #[test]
    fn integer_outside_i64_is_rejected() {
        let err = encode_canonical(&json!({"n": u64::MAX})).unwrap_err();
        assert_eq!(
            err,
            CanonicalError::IntegerOutOfRange {
                path: "$.n".to_string()
            }
        );
        assert_eq!(canonical_text(&json!(i64::MAX)), "9223372036854775807");
        assert_eq!(canonical_text(&json!(i64::MIN)), "-9223372036854775808");
        assert_eq!(canonical_text(&json!(0)), "0");
    }

    #[test]
    fn i128_uses_tagged_decimal_string() {
        for value in [i128::MIN, -1, 0, 7, i128::MAX] {
            let mut out = Vec::new();
            encode_i128_into(&mut out, value);
            let expected = encode_canonical(&json!({"i128": value.to_string()})).unwrap();
            assert_eq!(out, expected);
        }
        let mut out = Vec::new();
        encode_i128_into(&mut out, i128::MIN);
        assert_eq!(
            String::from_utf8(out).unwrap(),
            "{\"i128\":\"-170141183460469231731687303715884105728\"}"
        );
    }

    #[test]
    fn archive_row_extensions_encode_bits_and_hex() {
        let mut out = Vec::new();
        encode_f64_bits_into(&mut out, 1.0);
        encode_f64_bits_into(&mut out, -0.0);
        encode_bytes_into(&mut out, &[0x00, 0xab, 0xff]);
        assert_eq!(
            String::from_utf8(out).unwrap(),
            "{\"f64b\":\"3ff0000000000000\"}{\"f64b\":\"8000000000000000\"}{\"hex\":\"00abff\"}"
        );
        assert_eq!(ARCHIVE_ROW_ENCODING_VERSION, "crypto.v3.archive.row.v1");
    }

    #[test]
    fn tagged_hash_is_sha256_of_tag_nul_bytes_and_incremental() {
        assert_eq!(
            encode_hex(&tagged_hash(TEST_TAG, b"abc")),
            "ba089458037dc5fb52c65fc73ee3eb3882d72ea734550e680865d3c3fe8a2e22"
        );
        let mut hasher = TaggedHasher::new(TEST_TAG);
        hasher.update(b"a");
        hasher.update(b"bc");
        assert_eq!(hasher.finalize(), tagged_hash(TEST_TAG, b"abc"));
        assert_ne!(
            tagged_hash("crypto.v3.other.v1", b"abc"),
            tagged_hash(TEST_TAG, b"abc")
        );
    }
}
