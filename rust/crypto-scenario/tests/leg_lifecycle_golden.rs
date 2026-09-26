//! Golden primitive `leg_lifecycle` (ARCHITECTURE §7-2; `tests/v3/golden/primitive/golden_list.json`
//! consumer I27, checks C50-06 · C50-09): every case of the frozen Arm A vectors PASSes.
//! `exact` = states and final runtime all equal; `reject` = the same event is refused with the Arm A
//! message and the runtime before it matches.
use std::collections::BTreeSet;

use crypto_domain::num::Ts;
use crypto_scenario::leg::{
    LegEvent, LegEventKind, LegRuntime, LegState, apply_leg_event, can_publish_setup_terminal,
};
use serde::de::DeserializeOwned;
use serde_json::{Value, json};

const CASES: &str = include_str!("../../../tests/v3/golden/primitive/leg_lifecycle/cases.jsonl");
const LIST: &str = include_str!("../../../tests/v3/golden/primitive/golden_list.json");

type Checked<T> = Result<T, String>;

fn text<'a>(value: &'a Value, key: &str) -> Checked<&'a str> {
    value[key]
        .as_str()
        .ok_or_else(|| format!("`{key}` is not text"))
}

fn integer(value: &Value, key: &str) -> Checked<i64> {
    value[key]
        .as_i64()
        .ok_or_else(|| format!("`{key}` is not an integer"))
}

fn revision(value: &Value, key: &str) -> Checked<u64> {
    value[key]
        .as_u64()
        .ok_or_else(|| format!("`{key}` is not a revision"))
}

/// Golden adapter: legacy lower snake case → the v3 enum's SCREAMING_SNAKE_CASE.
fn legacy_enum<T: DeserializeOwned>(value: &Value) -> Checked<T> {
    let name = value
        .as_str()
        .ok_or("enum is not text")?
        .to_ascii_uppercase();
    serde_json::from_value(Value::String(name.clone())).map_err(|e| format!("{name}: {e}"))
}

fn legacy_name(state: LegState) -> Checked<String> {
    let value = serde_json::to_value(state).map_err(|e| e.to_string())?;
    Ok(value
        .as_str()
        .ok_or("state is not text")?
        .to_ascii_lowercase())
}

fn runtime_from(value: &Value, scenario_id: &str, leg_id: &str) -> Checked<LegRuntime> {
    let seen = value["seen_event_ids"].as_array().ok_or("seen_event_ids")?;
    Ok(LegRuntime {
        scenario_id: scenario_id.to_string(),
        leg_id: leg_id.to_string(),
        state: legacy_enum(&value["state"])?,
        revision: revision(value, "revision")?,
        last_occurred_at: Ts(integer(value, "last_occurred_at_us")?),
        seen_event_ids: seen
            .iter()
            .map(|id| id.as_str().map(str::to_string).ok_or("seen id"))
            .collect::<Result<BTreeSet<_>, _>>()?,
    })
}

fn runtime_json(runtime: &LegRuntime) -> Checked<Value> {
    Ok(json!({
        "last_occurred_at_us": runtime.last_occurred_at.0,
        "revision": runtime.revision,
        "seen_event_ids": runtime.seen_event_ids.iter().collect::<Vec<_>>(),
        "state": legacy_name(runtime.state)?,
    }))
}

fn event_from(value: &Value) -> Checked<LegEvent> {
    Ok(LegEvent {
        event_id: text(value, "event_id")?.to_string(),
        scenario_id: text(value, "scenario_id")?.to_string(),
        leg_id: text(value, "leg_id")?.to_string(),
        kind: legacy_enum::<LegEventKind>(&value["kind"])?,
        revision: revision(value, "revision")?,
        occurred_at: Ts(integer(value, "occurred_at_us")?),
    })
}

/// Messages compare without case and `_` (Rust Debug names `IntentEmitted` vs legacy
/// `intent_emitted`).
fn normalize(message: &str) -> String {
    message.to_ascii_lowercase().replace('_', "")
}

fn check_reduce_case(case: &Value) -> Checked<()> {
    let id = text(case, "case_id")?;
    let input = &case["input"];
    let expected = &case["expected"];
    let mut runtime = runtime_from(
        &input["initial"],
        text(input, "scenario_id")?,
        text(input, "leg_id")?,
    )?;
    let mut states = Vec::new();
    let events = input["events"].as_array().ok_or("events")?;
    for (index, event) in events.iter().enumerate() {
        match apply_leg_event(&runtime, &event_from(event)?) {
            Ok(next) => {
                states.push(legacy_name(next.state)?);
                runtime = next;
            }
            Err(error) => {
                assert_eq!(
                    case["compare"], "reject",
                    "{id}: unexpected refusal {error}"
                );
                assert_eq!(expected["failed_event_index"], index, "{id}");
                assert_eq!(expected["states_before_error"], json!(states), "{id}");
                assert_eq!(
                    expected["state_before_error"],
                    runtime_json(&runtime)?,
                    "{id}"
                );
                let message = text(expected, "error_message")?;
                assert_eq!(normalize(&error.to_string()), normalize(message), "{id}");
                return Ok(());
            }
        }
    }
    assert_eq!(case["compare"], "exact", "{id}: expected a refusal");
    assert_eq!(expected["states"], json!(states), "{id}");
    assert_eq!(expected["final"], runtime_json(&runtime)?, "{id}");
    Ok(())
}

fn check_publish_case(case: &Value) -> Checked<()> {
    let expected = &case["expected"]["publishable"];
    for state in case["input"]["states"].as_array().ok_or("states")? {
        let name = state.as_str().ok_or("state name")?;
        let publishable = can_publish_setup_terminal(legacy_enum(state)?);
        assert_eq!(Value::Bool(publishable), expected[name], "{name}");
    }
    Ok(())
}

#[test]
fn every_leg_lifecycle_golden_case_passes() -> Checked<()> {
    let list: Value = serde_json::from_str(LIST).map_err(|e| e.to_string())?;
    let mut rows = 0;
    for line in CASES.lines().filter(|line| !line.trim().is_empty()) {
        let case: Value = serde_json::from_str(line).map_err(|e| e.to_string())?;
        assert_eq!(case["schema"], "golden.v1");
        assert_eq!(case["legacy_git_sha"], list["legacy_git_sha"]);
        match text(&case, "legacy_symbol")? {
            "entry/lifecycle.py::reduce_leg" => check_reduce_case(&case)?,
            "entry/lifecycle.py::can_publish_setup_terminal" => check_publish_case(&case)?,
            other => return Err(format!("unexpected legacy symbol {other}")),
        }
        rows += 1;
    }
    let expected_rows = &list["primitives"]["leg_lifecycle"]["rows"];
    assert_eq!(expected_rows, rows, "every golden row was replayed");
    Ok(())
}
