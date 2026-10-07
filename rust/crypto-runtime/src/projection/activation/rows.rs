use super::*;
use serde_json::json;

fn object(value: Value) -> Map<String, Value> {
    match value {
        Value::Object(row) => row,
        _ => unreachable!("literal JSON object"),
    }
}
pub(super) fn scope(at: Ts, error: Option<&str>, evicted: u64) -> Map<String, Value> {
    object(
        json!({"key":"observed:activation-receipts", "kind":"ACTIVATION_RECEIPT_SCOPE",
            "observed_at_us":at.0, "state":if error.is_some() || evicted != 0 {"MISSING"} else {"BOUNDED_RECENT"},
            "evicted_receipts":evicted.to_string(),
            "history_scope":"CURRENT_SESSION_AND_VERIFIED_RECOVERY_SUFFIX;PRE_CHECKPOINT_UNREMEMBERED_REQUEST_PROOF_UNAVAILABLE",
            "reason":error.unwrap_or(if evicted != 0 {"ACTIVATION_RECEIPT_HISTORY_EVICTED_BY_NATIVE_BUDGET"}
                else {"ORIGINAL_HISTORICAL_APPLICATION_CUT_NOT_IN_CURRENT_CACHE"}),
        }),
    )
}
pub(super) fn request_rows(
    request: &PackageActivation,
    hash: Digest32,
    at: Ts,
    transport: Option<&Transport>,
    proof: Option<&Map<String, Value>>,
) -> Vec<Map<String, Value>> {
    let prefix = format!("observed:activation:{}", hash.to_hex());
    let mut row = object(
        json!({"key":prefix, "kind":"ACTIVATION_RECEIPT", "state":"QUEUED",
            "command_id":request.command_id, "nonce":request.nonce, "request_hash":hash.to_hex(),
            "requested_at_us":request.requested_at.0, "observed_at_us":at.0,
            "expected_generation":request.expected_generation.to_string(),
            "expected_kill_epoch":request.expected_kill_epoch.to_string(),
            "reason":"AWAITING_COMPLETED_NATIVE_ACTIVATION_CUT",
        }),
    );
    if let Some(transport) = transport {
        row.insert(
            "transport_seq".into(),
            json!(transport.sequence.to_string()),
        );
        row.insert("requested_by".into(), json!(transport.requested_by));
        row.insert("submitted_at_us".into(), json!(transport.submitted_at.0));
    }
    if let Some(proof) = proof {
        row.extend(proof.clone());
    }
    let mut output = Vec::with_capacity(request.active.len() + 1);
    let state = row.get("state").cloned().unwrap_or(Value::Null);
    output.push(row);
    for (index, package) in request.active.iter().enumerate() {
        output.push(object(json!({"key":format!("{prefix}:package:{index}"), "kind":"ACTIVATION_REQUEST_PACKAGE",
            "request_hash":hash.to_hex(), "command_id":request.command_id, "state":state,
            "package_id":package.key.id, "package_version":package.key.version,
            "content_hash":package.content_hash.to_hex(), "ir_hash":package.ir_hash.to_hex(),
            "priority":package.priority.to_string(),
            "symbols":json!(package.symbols).to_string(),
            "scenario_tfs":json!(package.scenario_tfs).to_string(),
            "requested_at_us":request.requested_at.0, "observed_at_us":at.0,
            "source_ref":"ORIGINAL_PACKAGE_ACTIVATION_BODY;REQUEST_SCOPE_NOT_CURRENT_ACTIVE_STATE",
        })));
    }
    output
}
pub(super) fn request_text_fits(
    request: &PackageActivation,
    transport: Option<&Transport>,
    max: usize,
) -> bool {
    [&request.schema, &request.command_id, &request.nonce]
        .iter()
        .all(|text| text.len() <= max)
        && request
            .active
            .iter()
            .all(|package| package.key.id.len() <= max && package.key.version.len() <= max)
        && transport.is_none_or(|transport| transport.requested_by.len() <= max)
}
