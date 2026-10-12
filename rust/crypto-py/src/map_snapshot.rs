//! `map_snapshot` binding (ARCHITECTURE.md §1-1 row 10; STRATEGY §3 OBS-03).
//!
//! Delegates to [`crypto_map::producers::build_pit_facts`] over bars supplied as one Arrow IPC
//! `RecordBatch` (`crate::bars`); the map policy is the canon `MapPolicy::v3_initial()` (no
//! ablation override wired through this boundary yet — future PLAN item, canon silent on a
//! crypto-py policy override contract).
//!
//! **Output scope (canon silent, decision recorded here):** `PitFacts` holds both the live
//! `members` (flat, one row per anchor — OBS-04's input) and the first-layer zone lineage
//! (`zones()`: nested per-level revision chains with reactions/held facts, not row-uniform). Only
//! `members` is columnar; the zone lineage has no natural Arrow shape without a JSON layer this
//! crate does not have. This first landing returns `members` only, plus `symbol` / `decision_at_us`
//! / `unscaled` as **Arrow schema metadata** (no JSON needed for scalars accompanying a table). A
//! follow-up PLAN item can add a second, flattened "zone state at decision_at" table once a
//! consumer needs it.
//!
//! `parent_level_id` is `LevelId`'s own `Display` (16-lowercase-hex-digit `u64` id wire form,
//! `crypto_domain::ids::encode_u64_id`, lead decision 2026-09-27) — not this crate's own encoding.
use std::collections::{BTreeMap, HashMap};
use std::sync::Arc;

use arrow::array::{ArrayRef, Int64Array, StringArray};
use arrow::datatypes::{DataType, Field, Schema};
use crypto_domain::bar::Bar;
use crypto_domain::num::{Px, Ts};
use crypto_domain::time::Tf;
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{MapBars, ProducerInput, build_pit_facts};
use pyo3::prelude::*;

use crate::arrow_io::{read_one_batch, write_one_batch};
use crate::bars::read_bars;
use crate::pyerr::to_value_error;
use crate::vocab::{format_anchor_kind, format_member_source, format_tf, parse_symbol};

fn bucket_by_tf(bars: Vec<Bar>) -> PyResult<BTreeMap<Tf, Vec<Bar>>> {
    let mut buckets: BTreeMap<Tf, Vec<Bar>> = BTreeMap::new();
    for bar in bars {
        match bar.tf {
            Tf::MO1 | Tf::W1 | Tf::D1 | Tf::H4 | Tf::H1 => {
                buckets.entry(bar.tf).or_default().push(bar);
            }
            other => {
                return Err(to_value_error(format!(
                    "map_snapshot bars must be MO1·W1·D1·H4·H1, found {other:?}"
                )));
            }
        }
    }
    Ok(buckets)
}

/// `bars_ipc` = the `crate::bars` schema, MO1·W1·D1·H4·H1 rows only (any order; grouped here by
/// `tf`, each group kept in row order — the caller supplies bars already sorted ascending by
/// `open_time`, as `build_pit_facts` requires).
#[pyfunction]
pub fn map_snapshot(
    bars_ipc: &[u8],
    symbol: &str,
    decision_at_us: i64,
    tick_e8: i64,
) -> PyResult<Vec<u8>> {
    let symbol = parse_symbol(symbol)?;
    let batch = read_one_batch(bars_ipc)?;
    let bars = read_bars(&batch)?;
    let mut buckets = bucket_by_tf(bars)?;
    let mo1 = buckets.remove(&Tf::MO1).unwrap_or_default();
    let w1 = buckets.remove(&Tf::W1).unwrap_or_default();
    let d1 = buckets.remove(&Tf::D1).unwrap_or_default();
    let h4 = buckets.remove(&Tf::H4).unwrap_or_default();
    let h1 = buckets.remove(&Tf::H1).unwrap_or_default();

    let input = ProducerInput {
        symbol,
        decision_at: Ts(decision_at_us),
        tick: Px(tick_e8),
        bars: MapBars {
            mo1: &mo1,
            w1: &w1,
            d1: &d1,
            h4: &h4,
            h1: &h1,
            m15: &[],
        },
    };
    let policy = MapPolicy::v3_initial();
    let facts = build_pit_facts(&input, &policy).map_err(to_value_error)?;

    let members = facts.members();
    let mut parent = Vec::with_capacity(members.len());
    let mut symbol_col = Vec::with_capacity(members.len());
    let mut tf_col = Vec::with_capacity(members.len());
    let mut source_col = Vec::with_capacity(members.len());
    let mut kind_col = Vec::with_capacity(members.len());
    let mut anchor_col = Vec::with_capacity(members.len());
    let mut formed_at_col = Vec::with_capacity(members.len());
    let mut available_at_col = Vec::with_capacity(members.len());
    for member in members {
        parent.push(member.parent.to_string());
        symbol_col.push(member.symbol.code().to_string());
        tf_col.push(format_tf(member.tf).to_string());
        source_col.push(format_member_source(member.source).to_string());
        kind_col.push(format_anchor_kind(member.kind).to_string());
        anchor_col.push(member.anchor.0);
        formed_at_col.push(member.formed_at.0);
        available_at_col.push(member.available_at.0);
    }

    let schema = Arc::new(
        Schema::new(vec![
            Field::new("parent_level_id", DataType::Utf8, false),
            Field::new("symbol", DataType::Utf8, false),
            Field::new("tf", DataType::Utf8, false),
            Field::new("source", DataType::Utf8, false),
            Field::new("kind", DataType::Utf8, false),
            Field::new("anchor_e8", DataType::Int64, false),
            Field::new("formed_at_us", DataType::Int64, false),
            Field::new("available_at_us", DataType::Int64, false),
        ])
        .with_metadata(HashMap::from([
            ("symbol".to_string(), facts.symbol().code().to_string()),
            (
                "decision_at_us".to_string(),
                facts.decision_at().0.to_string(),
            ),
            ("unscaled".to_string(), facts.unscaled().to_string()),
        ])),
    );
    let columns: Vec<ArrayRef> = vec![
        Arc::new(StringArray::from(parent)),
        Arc::new(StringArray::from(symbol_col)),
        Arc::new(StringArray::from(tf_col)),
        Arc::new(StringArray::from(source_col)),
        Arc::new(StringArray::from(kind_col)),
        Arc::new(Int64Array::from(anchor_col)),
        Arc::new(Int64Array::from(formed_at_col)),
        Arc::new(Int64Array::from(available_at_col)),
    ];
    write_one_batch(schema, columns)
}
