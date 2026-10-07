//! Explicit, disposable presentation inputs. These are not native trading or economic evidence.
use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;
use std::sync::Arc;

use arrow::array::{ArrayRef, BooleanArray, Int64Array, StringArray, UInt64Array};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::ipc::writer::FileWriter;
use arrow::record_batch::RecordBatch;
use crypto_domain::readmodel::{AXES, ColumnType, columns};
use serde_json::{Value, json};
#[path = "browser_fixture/enriched.rs"]
mod enriched;
use enriched::enrich_rows;
#[path = "browser_fixture/contexts.rs"]
mod contexts;

#[test]
#[ignore = "disposable fixture generation for explicitly requested browser presentation verification"]
fn create_browser_presentation_fixture() -> Result<(), Box<dyn std::error::Error>> {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../pipeline/scratch/desk-browser/readmodel-i35-context");
    fs::create_dir_all(&root)?;
    let cut = i64::try_from(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_micros(),
    )?;
    for axis in AXES {
        let definition = columns(axis).ok_or("missing readmodel domain schema")?;
        let mut rows = fixture_rows(axis);
        enrich_rows(axis, &mut rows);
        contexts::append_rows(axis, &mut rows);
        for row in &mut rows {
            for (field, value) in row.as_object_mut().ok_or("fixture object")? {
                if field.ends_with("_us")
                    && let Some(original) = value.as_i64()
                {
                    *value = json!(cut + (original - 1791158400000000_i64));
                }
            }
        }
        contexts::align_calendar(axis, &mut rows, cut);
        let metadata = HashMap::from([
            ("readmodel_schema".into(), format!("readmodel.{axis}.v1")),
            ("readmodel_axis".into(), axis.into()),
            ("generation".into(), "1".into()),
            ("as_of_us".into(), cut.to_string()),
            (
                "state".into(),
                if rows.is_empty() { "EMPTY" } else { "READY" }.into(),
            ),
            (
                "reason_codes".into(),
                "[\"ISOLATED_PRESENTATION_FIXTURE\"]".into(),
            ),
            (
                "policy_fingerprint".into(),
                "ISOLATED_PRESENTATION_FIXTURE".into(),
            ),
            (
                "ledger_ref".into(),
                "fixture:browser-presentation-only".into(),
            ),
            ("encoding".into(), "typed-columns.v1".into()),
        ]);
        let mut fields = Vec::new();
        let mut arrays: Vec<ArrayRef> = Vec::new();
        for column in definition {
            let values = rows.iter().map(|row| row.get(column.name));
            let (dtype, array): (DataType, ArrayRef) = match column.kind {
                ColumnType::Text => (
                    DataType::Utf8,
                    Arc::new(StringArray::from(
                        values
                            .map(|value| value.and_then(Value::as_str))
                            .collect::<Vec<_>>(),
                    )),
                ),
                ColumnType::Integer => (
                    DataType::Int64,
                    Arc::new(Int64Array::from(
                        values
                            .map(|value| value.and_then(Value::as_i64))
                            .collect::<Vec<_>>(),
                    )),
                ),
                ColumnType::Unsigned => (
                    DataType::UInt64,
                    Arc::new(UInt64Array::from(
                        values
                            .map(|value| value.and_then(Value::as_u64))
                            .collect::<Vec<_>>(),
                    )),
                ),
                ColumnType::Boolean => (
                    DataType::Boolean,
                    Arc::new(BooleanArray::from(
                        values
                            .map(|value| value.and_then(Value::as_bool))
                            .collect::<Vec<_>>(),
                    )),
                ),
            };
            fields.push(Field::new(column.name, dtype, column.name != "key"));
            arrays.push(array);
        }
        let schema = Arc::new(Schema::new_with_metadata(fields, metadata));
        let batch = RecordBatch::try_new(Arc::clone(&schema), arrays)?;
        let directory = root.join(axis);
        fs::create_dir_all(&directory)?;
        let file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(directory.join("gen-1.arrow"))?;
        let mut writer = FileWriter::try_new(file, &schema)?;
        writer.write(&batch)?;
        writer.finish()?;
    }
    Ok(())
}

fn fixture_rows(axis: &str) -> Vec<Value> {
    match axis {
        "assets" => {
            let mut rows = vec![
                json!({"key":"BTC","symbol":"BTC","kind":"SUMMARY","price_e8":"6400000000000","open_cards":1,"status":"FIXTURE","last_close_us":1791158400000000_i64}),
                json!({"key":"ETH","symbol":"ETH","kind":"SUMMARY","price_e8":"260000000000","open_cards":0,"status":"FIXTURE","last_close_us":1791158400000000_i64}),
            ];
            for index in 0..30_i64 {
                let open = 6_390_000_000_000_i64 + index * 300_000_000;
                rows.push(json!({"key":format!("BTC:M1:{index}"),"symbol":"BTC","kind":"BAR","tf":"M1","open_time_us":1791156600000000_i64 + index * 60_000_000,
                    "open_e8":open.to_string(),"high_e8":(open+700_000_000).to_string(),"low_e8":(open-300_000_000).to_string(),"close_e8":(open+400_000_000).to_string(),"volume_e8":"100000000","status":"FIXTURE"}));
            }
            rows
        }
        "map" => vec![
            json!({"key":"level-a","symbol":"BTC","tf":"H1","view_id":"fixture:level-a","phase":"TESTING","lo_e8":"6390000000000","hi_e8":"6410000000000","source_ref":"fixture:map"}),
        ],
        "cardbook" => vec![
            json!({"key":"fixture-card-a","symbol":"BTC","side":"Long","tf":"H1","variant":"SB","status":"CREATED","package_id":"REFERENCE_A","package_version":"0.39.0","recipe":"ACCEPTANCE","content_hash":"fixture:content:a","ir_hash":"fixture:ir:a","registry_generation":7,"card_revision":2,"source_ref":"fixture:card"}),
        ],
        "whynot" => vec![
            json!({"key":"fixture-reason","symbol":"BTC","package_id":"REFERENCE_B","recipe":"ACCEPTANCE","reason":"CAPABILITY_MISSING","at_us":1791158400000000_i64,"source_ref":"fixture:why-not"}),
        ],
        "campaigns" => vec![
            json!({"key":"fixture-campaign-a","symbol":"BTC","side":"Long","tf":"H1","qty_e8":"10000000","average_e8":"6390000000000","realtime_stop_e8":"6320000000000","close_stop_e8":"6360000000000","realized_e16":"123456789012345678901","fees_e16":"10000000000000000","funding_e16":"-2000000000000000","package_id":"REFERENCE_A","package_version":"0.39.0","recipe":"ACCEPTANCE","status":"FIXTURE","management_reason":"HOLD","opened_at_us":1791156600000000_i64,"content_hash":"fixture:content:a","ir_hash":"fixture:ir:a","registry_generation":7,"card_revision":2,"source_ref":"fixture:campaign"}),
        ],
        "orders" => vec![
            json!({"key":"fixture-order-a","symbol":"BTC","campaign_id":"fixture-campaign-a","side":"Long","qty_e8":"10000000","limit_e8":"6390000000000","state":"PARTIALLY_FILLED","reduce_only":false,"created_at_us":1791156600000000_i64,"package_id":"REFERENCE_A","package_version":"0.39.0","source_ref":"fixture:order"}),
        ],
        "capital" => vec![
            json!({"key":"fixture-campaign-a","symbol":"BTC","campaign_id":"fixture-campaign-a","planned_risk_e16":"1000000000000000000","filled_risk_e16":"800000000000000000","realized_e16":"123456789012345678901","fees_e16":"10000000000000000","funding_e16":"-2000000000000000","status":"FIXTURE"}),
        ],
        "capability" => vec![
            json!({"key":"BTC:MARK","symbol":"BTC","capability":"MARK","state":"READY","as_of_us":1791158400000000_i64,"reason":"ISOLATED_PRESENTATION_FIXTURE"}),
            json!({"key":"BTC:BOOK","symbol":"BTC","capability":"BOOK","state":"MISSING","as_of_us":1791158400000000_i64,"reason":"CAPABILITY_MISSING"}),
        ],
        "health" => vec![
            json!({"key":"runtime","kind":"RUNTIME","state":"FIXTURE","value":"ISOLATED_PRESENTATION_FIXTURE","reason":"ISOLATED_PRESENTATION_FIXTURE","as_of_us":1791158400000000_i64,"kill_epoch":4,"authority_mode":"Entries","registry_generation":7}),
            json!({"key":"package:REFERENCE_A","kind":"ACTIVE_PACKAGE","state":"ACTIVE","value":"REFERENCE_A 0.39.0","registry_generation":7,"technical_status":"PASS","economic_status":"NOT_RUN","as_of_us":1791158400000000_i64}),
            json!({"key":"projection","kind":"STORAGE","state":"READY","used_bytes":"64000","cap_bytes":"52428800","watermark":"W0","reason":"ISOLATED_PRESENTATION_FIXTURE","as_of_us":1791158400000000_i64}),
        ],
        _ => Vec::new(),
    }
}
