//! I30 golden primitives `stop_no_retreat` and `net_breakeven_line` (PLAN I30 C70-03 · C70-09;
//! `tests/v3/golden/primitive/golden_list.json` consumers "I30"; compare modes = golden_list
//! `compare_modes`; row format ARCHITECTURE §7-2 golden.v1). `add_risk_gate` (the third I30
//! consumer) is classified in `primitive_golden.rs`.
//!
//! - `stop_no_retreat` → `ratchet::no_retreat::{enforce_no_retreat, apply_stop_update,
//!   more_protective_stop}`. `apply_stop_update` rows map `position_version` to the line's own
//!   no-retreat version (`StopLine.version`, MGMT-05 per-field CAS). A negative version is refused
//!   at the `u64` boundary (the reject row).
//! - `net_breakeven_line` → `ratchet::breakeven::net_breakeven_line` with `f_m = f_t = rt / 2`,
//!   `slip = 0` (golden_list note).
#[allow(dead_code)]
mod golden_json;

use crypto_campaign::ratchet::RatchetError;
use crypto_campaign::ratchet::breakeven::net_breakeven_line;
use crypto_campaign::ratchet::no_retreat::{
    StopUpdate, apply_stop_update, enforce_no_retreat, more_protective_stop,
};
use crypto_domain::num::{Px, Rate};
use crypto_domain::shadow::StopLine;
use crypto_domain::symbol::Side;
use golden_json::{Json, parse_json};

const GOLDEN_LIST: &str = include_str!("../../../tests/v3/golden/primitive/golden_list.json");
const STOP_CASES: &str =
    include_str!("../../../tests/v3/golden/primitive/stop_no_retreat/cases.jsonl");
const BE_CASES: &str =
    include_str!("../../../tests/v3/golden/primitive/net_breakeven_line/cases.jsonl");

fn rows(text: &str) -> Result<Vec<Json>, String> {
    text.lines()
        .filter(|line| !line.trim().is_empty())
        .map(parse_json)
        .collect()
}

fn px(value: &Json) -> Result<Px, String> {
    i64::try_from(value.int()?)
        .map(Px)
        .map_err(|e| e.to_string())
}

fn opt_px(value: &Json) -> Result<Option<Px>, String> {
    match value {
        Json::Null => Ok(None),
        other => px(other).map(Some),
    }
}

fn side(value: &Json) -> Result<Side, String> {
    match value.str()? {
        "LONG" => Ok(Side::Long),
        "SHORT" => Ok(Side::Short),
        other => Err(format!("side `{other}`")),
    }
}

/// The I30 row counts in golden_list match the files.
#[test]
fn golden_list_names_the_i30_manage_primitives() {
    let list = parse_json(GOLDEN_LIST).unwrap();
    let consumers = list
        .get("consumers")
        .unwrap()
        .get("I30")
        .unwrap()
        .arr()
        .unwrap();
    let names: Vec<&str> = consumers.iter().map(|c| c.str().unwrap()).collect();
    for (name, text) in [
        ("stop_no_retreat", STOP_CASES),
        ("net_breakeven_line", BE_CASES),
    ] {
        assert!(names.contains(&name), "{name}");
        let declared = list
            .get("primitives")
            .and_then(|p| p.get(name))
            .and_then(|p| p.get("rows"))
            .and_then(Json::int)
            .unwrap();
        let rows = rows(text).unwrap();
        assert_eq!(rows.len() as i128, declared, "{name}");
        for row in rows {
            assert_eq!(row.get("primitive").unwrap().str().unwrap(), name);
            assert_eq!(row.get("schema").unwrap().str().unwrap(), "golden.v1");
        }
    }
}

/// `apply_stop_update` row → `(accepted, effective_stop, reason)`, or `Err` for a reject row.
fn apply_row(input: &Json) -> Result<(bool, Option<Px>, &'static str), String> {
    let version = |key: &str| -> Result<u64, String> {
        u64::try_from(input.get(key)?.int()?).map_err(|e| e.to_string())
    };
    let line = StopLine {
        px: px(input.get("current_stop_e8")?)?,
        version: version("position_version")?,
    };
    let proposed = px(input.get("proposed_stop_e8")?)?;
    let outcome = apply_stop_update(
        line,
        side(input.get("side")?)?,
        proposed,
        version("expected_position_version")?,
    )
    .map_err(|e| e.to_string())?;
    Ok(match outcome {
        StopUpdate::Accepted(next) => {
            assert_eq!(next.version, line.version + 1, "accepted bumps the version");
            (true, Some(next.px), "accepted")
        }
        StopUpdate::NoImprovement => (false, None, "no_improvement"),
        StopUpdate::Stale { .. } => (false, None, "stale_version"),
    })
}

#[test]
fn stop_no_retreat_golden_pass() {
    for case in rows(STOP_CASES).unwrap() {
        let id = case.get("case_id").unwrap().str().unwrap();
        let input = case.get("input").unwrap();
        let expected = case.get("expected").unwrap();
        let compare = case.get("compare").unwrap().str().unwrap();
        let symbol = case.get("legacy_symbol").unwrap().str().unwrap();
        match (symbol, compare) {
            ("position/stops.py::enforce_no_retreat", "exact") => {
                let stop = enforce_no_retreat(
                    side(input.get("side").unwrap()).unwrap(),
                    px(input.get("current_stop_e8").unwrap()).unwrap(),
                    px(input.get("proposed_stop_e8").unwrap()).unwrap(),
                )
                .unwrap();
                assert_eq!(
                    Some(stop),
                    opt_px(expected.get("stop_e8").unwrap()).unwrap(),
                    "{id}"
                );
            }
            ("position/stops.py::enforce_no_retreat", "reject") => {
                let refused = enforce_no_retreat(
                    side(input.get("side").unwrap()).unwrap(),
                    px(input.get("current_stop_e8").unwrap()).unwrap(),
                    px(input.get("proposed_stop_e8").unwrap()).unwrap(),
                );
                assert_eq!(refused, Err(RatchetError::NonPositivePrice), "{id}");
            }
            ("position/stops.py::apply_stop_update", "exact") => {
                let (accepted, effective, reason) = apply_row(input).unwrap();
                assert_eq!(
                    accepted,
                    expected.get("accepted").unwrap().bool().unwrap(),
                    "{id}"
                );
                assert_eq!(
                    effective,
                    opt_px(expected.get("effective_stop_e8").unwrap()).unwrap(),
                    "{id}"
                );
                assert_eq!(
                    reason,
                    expected.get("reason").unwrap().str().unwrap(),
                    "{id}"
                );
            }
            ("position/stops.py::apply_stop_update", "reject") => {
                assert!(apply_row(input).is_err(), "{id}");
            }
            ("position/service.py::more_protective_stop", "exact") => {
                let stop = more_protective_stop(
                    side(input.get("side").unwrap()).unwrap(),
                    opt_px(input.get("a_stop_e8").unwrap()).unwrap(),
                    opt_px(input.get("b_stop_e8").unwrap()).unwrap(),
                );
                assert_eq!(
                    stop,
                    opt_px(expected.get("stop_e8").unwrap()).unwrap(),
                    "{id}"
                );
            }
            other => panic!("{id}: unmapped row {other:?}"),
        }
    }
}

#[test]
fn net_breakeven_line_golden_pass() {
    for case in rows(BE_CASES).unwrap() {
        let id = case.get("case_id").unwrap().str().unwrap();
        let input = case.get("input").unwrap();
        for key in ["entry_leg_cost_rate", "exit_leg_cost_rate"] {
            assert_eq!(
                input.get(key).unwrap().str().unwrap(),
                "round_trip_cost_rate/2",
                "{id}"
            );
        }
        let round_trip = input.get("round_trip_cost_rate_e8").unwrap().int().unwrap();
        assert_eq!(round_trip % 2, 0, "{id}: exact half");
        let leg = Rate(i64::try_from(round_trip / 2).unwrap());
        let line = net_breakeven_line(
            side(input.get("side").unwrap()).unwrap(),
            px(input.get("entry_price_e8").unwrap()).unwrap(),
            leg,
            leg,
            px(input.get("slip_e8").unwrap()).unwrap(),
        );
        match case.get("compare").unwrap().str().unwrap() {
            "e8_round" => {
                let expected = case.get("expected").unwrap().get("line_e8_round").unwrap();
                let diff = i128::from(line.unwrap().0) - expected.int().unwrap();
                assert!(diff.abs() <= 1, "{id}: diff {diff}");
            }
            "reject" => assert_eq!(line, Err(RatchetError::InvalidCost), "{id}"),
            other => panic!("{id}: compare `{other}`"),
        }
    }
}
