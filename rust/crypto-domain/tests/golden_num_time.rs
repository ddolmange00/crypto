//! C20-08 cross golden, Rust side: `tests/golden/num_v1.json` and `tests/golden/time_v1.json` are
//! the shared contract; `python/tests/test_num_time_golden.py` reads the same files. Every case
//! must reproduce the expected integer / IEEE-754 bits / error kind exactly (byte difference 0).
use std::path::Path;

use crypto_domain::num::convert::{
    e8_to_f64, parse_decimal_e8, quantize_from_f64_snap, stat_to_e8, stat_to_hash_e8,
};
use crypto_domain::num::{
    self, CashFlow, Money, NUMERIC_CONTRACT_VERSION, NumError, Px, Qty, Rate, Rounding,
    parse_canonical_i128,
};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::Side;
use crypto_domain::time::{
    self, EpochUnit, LabelSemantics, MARKET_DATA_EPOCH_WINDOW, TIME_CONTRACT_VERSION, Tf, TimeError,
};
use serde_json::{Value, json};

fn load_golden(name: &str) -> Result<Value, String> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests")
        .join("golden")
        .join(name);
    let text =
        std::fs::read_to_string(&path).map_err(|e| format!("read {}: {e}", path.display()))?;
    serde_json::from_str(&text).map_err(|e| format!("parse {}: {e}", path.display()))
}

fn text<'a>(input: &'a Value, key: &str) -> Result<&'a str, String> {
    input
        .get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("input `{key}` is not a string"))
}

fn int_i64(input: &Value, key: &str) -> Result<i64, String> {
    let raw = text(input, key)?;
    raw.parse().map_err(|e| format!("input `{key}`={raw}: {e}"))
}

fn int_i128(input: &Value, key: &str) -> Result<i128, String> {
    let raw = text(input, key)?;
    raw.parse().map_err(|e| format!("input `{key}`={raw}: {e}"))
}

fn small_int(input: &Value, key: &str) -> Result<u32, String> {
    input
        .get(key)
        .and_then(Value::as_u64)
        .and_then(|v| u32::try_from(v).ok())
        .ok_or_else(|| format!("input `{key}` is not a small integer"))
}

fn float_bits(input: &Value, key: &str) -> Result<f64, String> {
    let hex = text(input, key)?;
    u64::from_str_radix(hex, 16)
        .map(f64::from_bits)
        .map_err(|e| format!("input `{key}`={hex}: {e}"))
}

fn enum_field<T: serde::de::DeserializeOwned>(input: &Value, key: &str) -> Result<T, String> {
    let value = input
        .get(key)
        .cloned()
        .ok_or_else(|| format!("input `{key}` missing"))?;
    serde_json::from_value(value).map_err(|e| format!("input `{key}`: {e}"))
}

fn rounding(input: &Value) -> Result<Rounding, String> {
    match text(input, "rounding")? {
        "FLOOR" => Ok(Rounding::Floor),
        "CEIL" => Ok(Rounding::Ceil),
        other => Err(format!("rounding {other}")),
    }
}

fn num_kind(error: &NumError) -> &'static str {
    match error {
        NumError::Overflow { .. } => "overflow",
        NumError::NotPositive { .. } => "not_positive",
        NumError::Negative { .. } => "negative",
        NumError::NonFinite => "non_finite",
        NumError::OutOfRange { .. } => "out_of_range",
        NumError::InvalidDecimal { .. } => "invalid_decimal",
        NumError::PrecisionLoss { .. } => "precision_loss",
        NumError::InvalidI128 { .. } => "invalid_i128",
    }
}

fn time_kind(error: &TimeError) -> &'static str {
    match error {
        TimeError::Overflow => "overflow",
        TimeError::Misaligned { .. } => "misaligned",
        TimeError::Implausible { .. } => "implausible",
        TimeError::UnsupportedTz { .. } => "unsupported_tz",
        TimeError::NotABarLabel => "not_a_bar_label",
        TimeError::NegativeLag => "negative_lag",
        TimeError::AvailableBeforeClose { .. } => "available_before_close",
        TimeError::InvalidDate { .. } => "invalid_date",
    }
}

fn num_outcome<T: ToString>(result: Result<T, NumError>) -> Value {
    match result {
        Ok(value) => json!({ "value": value.to_string() }),
        Err(error) => json!({ "error": num_kind(&error) }),
    }
}

fn time_outcome(result: Result<Ts, TimeError>) -> Value {
    match result {
        Ok(value) => json!({ "value": value.0.to_string() }),
        Err(error) => json!({ "error": time_kind(&error) }),
    }
}

fn evaluate_num(function: &str, input: &Value) -> Result<Value, String> {
    Ok(match function {
        "parse_decimal_e8" => num_outcome(parse_decimal_e8(text(input, "text")?)),
        "parse_decimal_e8_i64" => {
            num_outcome(Px::from_decimal_str(text(input, "text")?).map(|px| px.0))
        }
        "e8_to_f64" => {
            json!({ "f64b": format!("{:016x}", e8_to_f64(int_i128(input, "value")?).to_bits()) })
        }
        "stat_to_hash_e8" => num_outcome(stat_to_hash_e8(float_bits(input, "x")?)),
        "stat_to_e8" => num_outcome(stat_to_e8(float_bits(input, "x")?, rounding(input)?)),
        "quantize_from_f64_snap" => num_outcome(
            quantize_from_f64_snap(float_bits(input, "qty")?, Qty(int_i64(input, "step")?))
                .map(|qty| qty.0),
        ),
        "floor_to_tick" => num_outcome(
            num::floor_to_tick(Px(int_i64(input, "px")?), Px(int_i64(input, "tick")?))
                .map(|px| px.0),
        ),
        "ceil_to_tick" => num_outcome(
            num::ceil_to_tick(Px(int_i64(input, "px")?), Px(int_i64(input, "tick")?))
                .map(|px| px.0),
        ),
        "stop_outward" => num_outcome(
            num::stop_outward(
                Px(int_i64(input, "px")?),
                Px(int_i64(input, "tick")?),
                enum_field::<Side>(input, "side")?,
            )
            .map(|px| px.0),
        ),
        "floor_to_step" => num_outcome(
            num::floor_to_step(Qty(int_i64(input, "qty")?), Qty(int_i64(input, "step")?))
                .map(|qty| qty.0),
        ),
        "notional" => {
            json!({ "value": Money::notional(Px(int_i64(input, "px")?), Qty(int_i64(input, "qty")?)).0.to_string() })
        }
        "mul_rate" => num_outcome(
            Money(int_i128(input, "money")?)
                .mul_rate(Rate(int_i64(input, "rate")?), rounding(input)?)
                .map(|money| money.0),
        ),
        "settle_cash_flow" => {
            let flow = match text(input, "flow")? {
                "PAY" => CashFlow::Pay,
                "RECEIVE" => CashFlow::Receive,
                other => return Err(format!("flow {other}")),
            };
            num_outcome(
                num::settle_cash_flow(
                    Money(int_i128(input, "base")?),
                    Rate(int_i64(input, "rate")?),
                    flow,
                )
                .map(|money| money.0),
            )
        }
        "parse_canonical_i128" => num_outcome(parse_canonical_i128(text(input, "text")?)),
        other => return Err(format!("unknown num fn `{other}`")),
    })
}

fn evaluate_time(function: &str, input: &Value) -> Result<Value, String> {
    let tf = || enum_field::<Tf>(input, "tf");
    Ok(match function {
        "days_from_civil" => match time::days_from_civil(
            int_i64(input, "year")?,
            small_int(input, "month")?,
            small_int(input, "day")?,
        ) {
            Ok(days) => json!({ "value": days.to_string() }),
            Err(error) => json!({ "error": time_kind(&error) }),
        },
        "civil_from_days" => match time::civil_from_days(int_i64(input, "days")?) {
            Ok((year, month, day)) => {
                json!({ "value": { "year": year.to_string(), "month": month, "day": day } })
            }
            Err(error) => json!({ "error": time_kind(&error) }),
        },
        "bar_open" => time_outcome(tf()?.bar_open(Ts(int_i64(input, "at")?))),
        "bar_close" => time_outcome(tf()?.bar_close(Ts(int_i64(input, "open")?))),
        "parse_epoch" => time_outcome(time::parse_epoch(
            int_i64(input, "raw")?,
            enum_field::<EpochUnit>(input, "unit")?,
            MARKET_DATA_EPOCH_WINDOW,
        )),
        "normalize_tz" => match time::normalize_tz(text(input, "tz")?) {
            Ok(tz) => json!({ "value": tz }),
            Err(error) => json!({ "error": time_kind(&error) }),
        },
        "bar_open_from_label" => time_outcome(time::bar_open_from_label(
            Ts(int_i64(input, "label")?),
            enum_field::<LabelSemantics>(input, "semantics")?,
            tf()?,
        )),
        "historical_available_at" => time_outcome(time::historical_available_at(
            Ts(int_i64(input, "open")?),
            tf()?,
            Dur(int_i64(input, "lag")?),
        )),
        "check_bar_available_at" => match time::check_bar_available_at(
            Ts(int_i64(input, "open")?),
            tf()?,
            Ts(int_i64(input, "available_at")?),
        ) {
            Ok(()) => json!({ "value": "ok" }),
            Err(error) => json!({ "error": time_kind(&error) }),
        },
        other => return Err(format!("unknown time fn `{other}`")),
    })
}

/// Runs every case; returns the mismatch report lines and the number of cases.
fn run_golden(
    golden: &Value,
    evaluate: fn(&str, &Value) -> Result<Value, String>,
) -> Result<(Vec<String>, usize), String> {
    let cases = golden
        .get("cases")
        .and_then(Value::as_array)
        .ok_or("golden has no `cases` array")?;
    let mut mismatches = Vec::new();
    for case in cases {
        let id = case.get("id").and_then(Value::as_str).unwrap_or("?");
        let function = case
            .get("fn")
            .and_then(Value::as_str)
            .ok_or_else(|| format!("{id}: no fn"))?;
        let input = case.get("input").ok_or_else(|| format!("{id}: no input"))?;
        let expected = case
            .get("expected")
            .ok_or_else(|| format!("{id}: no expected"))?;
        let actual = evaluate(function, input).map_err(|e| format!("{id}: {e}"))?;
        if &actual != expected {
            mismatches.push(format!("{id} {input}: expected {expected}, got {actual}"));
        }
    }
    Ok((mismatches, cases.len()))
}

#[test]
fn num_golden_matches_python_byte_for_byte() -> Result<(), String> {
    let golden = load_golden("num_v1.json")?;
    assert_eq!(
        golden.get("contract_version").and_then(Value::as_str),
        Some(NUMERIC_CONTRACT_VERSION)
    );
    let (mismatches, count) = run_golden(&golden, evaluate_num)?;
    assert!(count >= 400, "num golden shrank to {count} cases");
    assert!(mismatches.is_empty(), "{}", mismatches.join("\n"));
    Ok(())
}

#[test]
fn time_golden_matches_python_byte_for_byte() -> Result<(), String> {
    let golden = load_golden("time_v1.json")?;
    assert_eq!(
        golden.get("contract_version").and_then(Value::as_str),
        Some(TIME_CONTRACT_VERSION)
    );
    let (mismatches, count) = run_golden(&golden, evaluate_time)?;
    assert!(count >= 190, "time golden shrank to {count} cases");
    assert!(mismatches.is_empty(), "{}", mismatches.join("\n"));
    Ok(())
}

#[test]
fn golden_evaluators_reject_unknown_functions() {
    assert!(evaluate_num("no_such_fn", &json!({})).is_err());
    assert!(evaluate_time("no_such_fn", &json!({})).is_err());
}
