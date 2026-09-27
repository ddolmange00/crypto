//! `canonical_hash` binding (ARCHITECTURE.md §1-1 row 10 · §5-6 · §5-7).
//!
//! Delegates to [`crypto_domain::canonical::tagged_hash`] only. Canonicalizing an arbitrary JSON
//! value (`encode_canonical`) needs a `serde_json::Value`, and this crate adds no `serde`/
//! `serde_json` dependency (task brief), so the boundary takes bytes that are *already* canonical
//! JSON (produced by the caller's own encoder — the Python twin `crypto_contracts.canonical`, or
//! this crate's own callers before they call in) and only tags + hashes them, exactly like the
//! Rust callers of `tagged_hash` do (e.g. `crypto-domain/src/fingerprint.rs`). No canonicalization
//! logic is reimplemented here.
use pyo3::prelude::*;

use crypto_domain::canonical::tagged_hash;
use crypto_domain::ids::Digest32;

/// `SHA-256(tag ‖ 0x00 ‖ canonical_bytes)`, hex-encoded (§5-6 tagged hash). `canonical_bytes` must
/// already be canonical JSON bytes (e.g. `encode_canonical` output); this function does not parse
/// or validate JSON.
#[pyfunction]
pub fn canonical_hash(tag: &str, canonical_bytes: &[u8]) -> PyResult<String> {
    let digest = Digest32(tagged_hash(tag, canonical_bytes));
    Ok(digest.to_hex())
}
