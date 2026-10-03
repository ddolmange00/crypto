//! Tiny synthetic I47 artifacts; all writes stay inside this worktree.
#![allow(dead_code)]
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_domain::time::{civil_from_days, days_from_civil};
use crypto_runtime::replay::context::{
    ContextSwitches, cot_ctx, liquidity_ctx, oi_aggregate_ctx, sentiment_ctx,
};
use serde_json::{Value, json};
use std::path::Path;
use tempfile::TempDir;
pub type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
pub const BASE: i64 = 1_750_118_400_000_000; // 2025-06-17 UTC, synthetic Tuesday.
pub const END: i64 = BASE + 400 * Dur::DAY.0;

pub fn temp_root() -> Fallible<TempDir> {
    let scratch = Path::new(env!("CARGO_MANIFEST_DIR")).join("../.scratch/i47");
    std::fs::create_dir_all(&scratch)?;
    Ok(TempDir::new_in(scratch)?)
}
pub fn write(root: &Path, path: &str, text: &str) -> Fallible<()> {
    let file = root.join(path);
    std::fs::create_dir_all(file.parent().ok_or("parent")?)?;
    std::fs::write(file, text)?;
    Ok(())
}
pub fn document(schema: &str, symbol: Option<&str>, rows: Vec<Value>) -> String {
    let mut doc = json!({"schema":schema, "rows":rows});
    if let Some(symbol) = symbol {
        doc["symbol"] = json!(symbol);
    }
    doc.to_string()
}
pub fn seed(root: &Path) -> Fallible<()> {
    write(
        root,
        sentiment_ctx::FILE,
        &document(sentiment_ctx::SCHEMA, None, vec![]),
    )?;
    write(
        root,
        liquidity_ctx::FILE,
        &document(liquidity_ctx::SCHEMA, None, vec![]),
    )?;
    for symbol in ["BTC", "ETH"] {
        write(
            root,
            &format!("positioning/cftc_tff_{}.v1.json", symbol.to_lowercase()),
            &document(cot_ctx::SCHEMA, Some(symbol), vec![]),
        )?;
    }
    for symbol in CORE_SYMBOLS {
        let code = format!("{symbol:?}");
        write(
            root,
            &format!("cross_venue/oi_aggregate_{}.v1.json", code.to_lowercase()),
            &document(oi_aggregate_ctx::SCHEMA, Some(&code), vec![]),
        )?;
    }
    Ok(())
}
pub fn switches() -> ContextSwitches {
    ContextSwitches {
        funding: false,
        providers: false,
        micro: false,
        liquidation: false,
        event_window: false,
        macro_regime: false,
        macro_surprise: false,
        text_layer: false,
        options_context: false,
        cross_venue_context: false,
        ..ContextSwitches::V3_INITIAL
    }
}
pub fn all_axes() -> ContextSwitches {
    ContextSwitches {
        sentiment: true,
        liquidity: true,
        cot: true,
        oi_aggregate: true,
        ..switches()
    }
}
pub fn sentiment(value: u8, at: i64, available: i64) -> Value {
    json!({"at_us":at, "available_at_us":available, "value":value})
}
pub fn supply_document(change: i128, available_lag: i64) -> String {
    let base = 25_000_000_000_000_000_000i128;
    let rows: Vec<String> = (0..=30)
        .map(|d| {
            let value = if d == 30 {
                base + base * change / 100
            } else {
                base
            };
            let at = BASE + d * Dur::DAY.0;
            format!(
                r#"{{"at_us":{at},"available_at_us":{},"total_circulating_usd_e8":{value}}}"#,
                at + available_lag
            )
        })
        .collect();
    format!(
        r#"{{"schema":"{}","rows":[{}]}}"#,
        liquidity_ctx::SCHEMA,
        rows.join(",")
    )
}
pub fn cot_rows(symbol: Symbol, count: usize, last_long: bool) -> Fallible<Vec<Value>> {
    let first_day = days_from_civil(2025, 1, 7)?; // Tuesday.
    let codes = match symbol {
        Symbol::BTC => ["133741", "133742"],
        _ => ["146021", "146022"],
    };
    let mut rows = Vec::new();
    for k in 0..count {
        let day = first_day + k as i64 * 7;
        let (y, m, d) = civil_from_days(day)?;
        let release = day * Dur::DAY.0 + 3 * Dur::DAY.0;
        for (index, code) in codes.into_iter().enumerate() {
            // Different market sizes/counts: weighted BASE ratio, not mean of percentages.
            let oi = if index == 0 { 100_000 } else { 10_000 };
            let net = if k + 1 == count {
                if last_long { oi / 2 } else { -oi / 2 }
            } else if k % 2 == 0 {
                oi / 100
            } else {
                -oi / 100
            };
            rows.push(
                json!({"as_of":format!("{y:04}-{m:02}-{d:02}"),"market_code":code,
                "release_at_us":release,"available_at_us":release+1,
                "open_interest_base_e8":oi,"lev_money_long_base_e8":oi/2+net,
                "lev_money_short_base_e8":oi/2,"provenance":"B_RECONSTRUCTED"}),
            );
        }
    }
    Ok(rows)
}
pub fn write_cot(root: &Path, symbol: Symbol, rows: Vec<Value>) -> Fallible<()> {
    let code = format!("{symbol:?}");
    write(
        root,
        &format!("positioning/cftc_tff_{}.v1.json", code.to_lowercase()),
        &document(cot_ctx::SCHEMA, Some(&code), rows),
    )
}
pub fn oi_rows(rate: i64) -> Vec<Value> {
    (0..24)
        .map(|h| {
            json!({"at_us":BASE+h*Dur::HOUR.0,"available_at_us":BASE+h*Dur::HOUR.0+1,
        "complete":true,"aggregate_single_base_e8":100000,"weighted_funding_per_hour_e8":rate,
        "venues_expected":["binance","bybit"],"venues_present":["binance","bybit"],
        "weighted_funding_venues":["binance","bybit"]})
        })
        .collect()
}
pub fn write_oi(root: &Path, symbol: Symbol, rows: Vec<Value>) -> Fallible<()> {
    let code = format!("{symbol:?}");
    write(
        root,
        &format!("cross_venue/oi_aggregate_{}.v1.json", code.to_lowercase()),
        &document(oi_aggregate_ctx::SCHEMA, Some(&code), rows),
    )
}
pub fn cot_at(rows: &[Value]) -> Fallible<Ts> {
    Ok(Ts(rows
        .last()
        .and_then(|r| r["available_at_us"].as_i64())
        .ok_or("COT time")?))
}
