//! `u64_id!` wire form (lead decision 2026-09-27, ARCHITECTURE §5-6): every id is exactly 16
//! lowercase hex digits in serde and canonical JSON, so a digest-derived id ≥ 2^63 seals.
use crypto_domain::canonical::encode_canonical;
use crypto_domain::ids::{CardId, EpisodeId, canonical_digest, parse_u64_id};
use serde_json::json;

#[test]
fn u64_ids_are_fixed_width_hex_across_the_full_range() {
    let big = CardId(0xfedc_ba98_7654_3210);
    let wire = serde_json::to_value(big).unwrap();
    assert_eq!(wire, json!("fedcba9876543210"));
    assert_eq!(serde_json::from_value::<CardId>(wire.clone()).unwrap(), big);
    assert_eq!(
        serde_json::to_value(EpisodeId(42)).unwrap(),
        json!("000000000000002a")
    );
    assert_eq!(big.to_string(), "fedcba9876543210");
    let bytes = encode_canonical(&json!({ "card_id": wire })).unwrap();
    assert_eq!(bytes, br#"{"card_id":"fedcba9876543210"}"#.to_vec());
    assert!(
        canonical_digest("crypto.v3.test.v1", &big).is_ok(),
        "no i64 refusal"
    );
    for bad in [
        json!(42),
        json!("2a"),
        json!("000000000000002A"),
        json!("000000000000002g"),
    ] {
        assert!(serde_json::from_value::<CardId>(bad).is_err());
    }
    assert!(parse_u64_id("ffffffffffffffff").is_ok());
}
