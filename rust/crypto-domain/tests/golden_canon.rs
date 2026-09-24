//! C20-08 cross golden, Rust side: `tests/golden/canon_v1.json` pins canonical JSON bytes, tagged
//! SHA-256, the wire form of domain contract objects and the RunKey / DecisionHash chain
//! (ARCHITECTURE.md §5-6 · §5-7). `python/tests/test_num_time_golden.py` reads the same file.
use std::path::Path;

use crypto_domain::authority::{AuthorityState, OperatorCommand};
use crypto_domain::bar::Bar;
use crypto_domain::campaign::ManageIntent;
use crypto_domain::canonical::{CanonicalError, encode_canonical, encode_hex, tagged_hash};
use crypto_domain::envelope::ORDERING_CONTRACT_VERSION;
use crypto_domain::envelope::TapeOrderKey;
use crypto_domain::fingerprint::{DecisionChain, RunKey, SemanticFingerprint, transition_digest};
use crypto_domain::ids::Digest32;
use crypto_domain::level::LevelEvent;
use crypto_domain::num::NUMERIC_CONTRACT_VERSION;
use crypto_domain::time::TIME_CONTRACT_VERSION;
use crypto_domain::trigger::EntryIntent;
use serde::Serialize;
use serde::de::DeserializeOwned;
use serde_json::Value;
use std::collections::BTreeMap;

fn load_golden() -> Result<Value, String> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("golden")
        .join("canon_v1.json");
    let text =
        std::fs::read_to_string(&path).map_err(|e| format!("read {}: {e}", path.display()))?;
    serde_json::from_str(&text).map_err(|e| format!("parse {}: {e}", path.display()))
}

fn str_field<'a>(value: &'a Value, key: &str) -> Result<&'a str, String> {
    value
        .get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("`{key}` is not a string"))
}

fn digest(value: &Value, key: &str) -> Result<Digest32, String> {
    Digest32::from_hex(str_field(value, key)?).map_err(|e| e.to_string())
}

/// Typed round trip: the golden JSON must deserialize (invariants checked) and serialize back to
/// the identical JSON value.
fn typed_roundtrip<T: Serialize + DeserializeOwned>(value: &Value) -> Result<Value, String> {
    let typed: T = serde_json::from_value(value.clone()).map_err(|e| e.to_string())?;
    serde_json::to_value(&typed).map_err(|e| e.to_string())
}

fn typed_object(object: &str, value: &Value) -> Result<Value, String> {
    match object {
        "AuthorityState" => typed_roundtrip::<AuthorityState>(value),
        "OperatorCommand" => typed_roundtrip::<OperatorCommand>(value),
        "Bar" => typed_roundtrip::<Bar>(value),
        "LevelEvent" => typed_roundtrip::<LevelEvent>(value),
        "EntryIntent" => {
            let intent: EntryIntent =
                serde_json::from_value(value.clone()).map_err(|e| e.to_string())?;
            let resealed = EntryIntent::seal(intent.body.clone()).map_err(|e| e.to_string())?;
            if resealed != intent {
                return Err("EntryIntent::seal disagrees with the golden intent_hash".into());
            }
            serde_json::to_value(&intent).map_err(|e| e.to_string())
        }
        "TapeOrderKey" => typed_roundtrip::<TapeOrderKey>(value),
        "ManageIntent" => typed_roundtrip::<ManageIntent>(value),
        other => Err(format!("unknown object `{other}`")),
    }
}

#[test]
fn canonical_bytes_hashes_and_object_wire_forms_match_python() -> Result<(), String> {
    let golden = load_golden()?;
    let tag = str_field(&golden, "tag")?;
    let cases = golden
        .get("cases")
        .and_then(Value::as_array)
        .ok_or("no cases")?;
    let mut report = Vec::new();
    let mut objects = 0;
    for case in cases {
        let id = str_field(case, "id")?;
        let value = case.get("value").ok_or_else(|| format!("{id}: no value"))?;
        let expected = case
            .get("expected")
            .ok_or_else(|| format!("{id}: no expected"))?;
        if let Some(object) = case.get("object").and_then(Value::as_str) {
            objects += 1;
            match typed_object(object, value) {
                Ok(roundtrip) if &roundtrip == value => {}
                Ok(roundtrip) => report.push(format!("{id}: {object} wire form {roundtrip}")),
                Err(error) => report.push(format!("{id}: {object}: {error}")),
            }
        }
        let actual = match encode_canonical(value) {
            Ok(bytes) => serde_json::json!({
                "hex": encode_hex(&bytes),
                "tagged_sha256": encode_hex(&tagged_hash(tag, &bytes)),
            }),
            Err(CanonicalError::Float { .. }) => serde_json::json!({ "error": "float" }),
            Err(CanonicalError::IntegerOutOfRange { .. }) => {
                serde_json::json!({ "error": "integer_out_of_range" })
            }
        };
        if &actual != expected {
            report.push(format!("{id}: expected {expected}, got {actual}"));
        }
    }
    assert!(cases.len() >= 16 && objects >= 8, "golden shrank");
    assert!(report.is_empty(), "{}", report.join("\n"));
    Ok(())
}

#[test]
fn run_key_and_decision_chain_match_python() -> Result<(), String> {
    let golden = load_golden()?;
    let chain = golden.get("chain").ok_or("no chain")?;
    let run_key = RunKey::derive(
        digest(chain, "tape_hash")?,
        digest(chain, "fingerprint")?,
        digest(chain, "package_set_hash")?,
        digest(chain, "capability_mask_hash")?,
    );
    assert_eq!(run_key.0, digest(chain, "run_key")?);
    let mut decisions = DecisionChain::genesis(&run_key);
    assert_eq!(decisions.head, digest(chain, "genesis_head")?);
    let pushes = chain
        .get("pushes")
        .and_then(Value::as_array)
        .ok_or("no pushes")?;
    for push in pushes {
        let transition = push.get("transition").ok_or("no transition")?;
        let computed = transition_digest(transition).map_err(|e| e.to_string())?;
        assert_eq!(computed, digest(push, "transition_digest")?);
        let seq: u64 = str_field(push, "seq")?
            .parse()
            .map_err(|e| format!("seq: {e}"))?;
        let head = decisions.push(seq, computed).map_err(|e| e.to_string())?;
        assert_eq!(head, digest(push, "head")?);
    }
    assert_eq!(pushes.len(), 3);
    // Ledger order only: a repeated or earlier seq is refused and leaves the head unchanged.
    let before = decisions;
    assert!(decisions.push(5, before.head).is_err());
    assert!(decisions.push(4, before.head).is_err());
    assert_eq!(decisions, before);
    Ok(())
}

fn fingerprint(latency_model_version: &str) -> SemanticFingerprint {
    SemanticFingerprint {
        engine_version: crypto_domain::KERNEL_VERSION.to_string(),
        domain_schema_hash: Digest32([1; 32]),
        map_policy_version: "map.v1".to_string(),
        lsm_policy_version: "lsm.v1".to_string(),
        trend_policy_version: "trend.v1".to_string(),
        scenario_policy_version: "scenario.v1".to_string(),
        recipe_set_hash: Digest32([2; 32]),
        campaign_policy_version: "campaign.v1".to_string(),
        execution_model_version: "exec.v1".to_string(),
        cost_model_version: "cost.v1".to_string(),
        config_hashes: BTreeMap::from([("risk".to_string(), Digest32([3; 32]))]),
        calibration_versions: BTreeMap::new(),
        numeric_contract_version: NUMERIC_CONTRACT_VERSION.to_string(),
        time_contract_version: TIME_CONTRACT_VERSION.to_string(),
        ordering_contract_version: ORDERING_CONTRACT_VERSION.to_string(),
        latency_model_version: latency_model_version.to_string(),
        capability_mask_hash: Digest32([4; 32]),
        calibration_set_hash: Digest32([5; 32]),
    }
}

#[test]
fn policy_fingerprint_ignores_only_the_latency_model() -> Result<(), String> {
    let (a, b) = (fingerprint("lat.v1"), fingerprint("lat.v2"));
    let digest = |f: &SemanticFingerprint| f.digest().map_err(|e| e.to_string());
    let policy = |f: &SemanticFingerprint| f.policy_fingerprint().map_err(|e| e.to_string());
    assert_ne!(
        digest(&a)?,
        digest(&b)?,
        "the semantic fingerprint includes latency"
    );
    assert_eq!(
        policy(&a)?,
        policy(&b)?,
        "M1 judges the policy fingerprint (§5-7)"
    );
    let mut other_policy = fingerprint("lat.v1");
    other_policy.map_policy_version = "map.v2".to_string();
    assert_ne!(policy(&a)?, policy(&other_policy)?);
    assert_ne!(digest(&a)?, policy(&a)?, "distinct tags");
    Ok(())
}
