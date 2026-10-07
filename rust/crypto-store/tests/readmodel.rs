//! Actual IPC publication: precision, atomic refusal, writer ownership and bounded generations.
use arrow::array::{Array, StringArray};
use arrow::ipc::reader::FileReader;
use crypto_domain::readmodel::{AxisProjection, ReadModelState};
use crypto_store::ledger::{LockOwner, Watermark};
use crypto_store::readmodel::{ReadModelPolicy, ReadModelWriter};
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use serde_json::json;
use std::error::Error;
use std::fs::File;
type TestResult = Result<(), Box<dyn Error>>;
struct Free;
impl FreeSpaceProbe for Free {
    fn read_available_bytes(&self, _: &std::path::Path) -> std::io::Result<u64> {
        Ok(1 << 40)
    }
}
fn writer(
    path: &std::path::Path,
    policy: ReadModelPolicy,
) -> Result<ReadModelWriter, Box<dyn Error>> {
    Ok(ReadModelWriter::open(
        path,
        policy,
        Preflight {
            min_free: ByteSize(1024),
            write_multiplier: DecimalMilli(1500),
        },
        Box::new(Free),
        LockOwner::current("readmodel-test"),
    )?)
}
fn projection() -> Result<AxisProjection, Box<dyn Error>> {
    Ok(AxisProjection {
        axis: "capital".into(),
        as_of_us: 123,
        state: ReadModelState::Ready,
        reason_codes: Vec::new(),
        policy_fingerprint: "a".repeat(64),
        ledger_ref: "original-ledger:7".into(),
        rows: vec![
            json!({"key":"캠페인","realized_e16":(1_i128 << 100).to_string(),"status":"OPEN"})
                .as_object()
                .ok_or("row")?
                .clone(),
        ],
    })
}
#[test]
fn original_decimal_and_two_generations_survive_ipc_without_rewrites() -> TestResult {
    let dir = tempfile::tempdir()?;
    let policy = ReadModelPolicy::default();
    let mut sink = writer(dir.path(), policy)?;
    assert!(writer(dir.path(), policy).is_err());
    let original = projection()?;
    assert_eq!(sink.publish(&original)?, 1);
    let first = dir.path().join("capital/gen-1.arrow");
    let bytes = std::fs::read(&first)?;
    let mut reader = FileReader::try_new(File::open(&first)?, None)?;
    assert_eq!(
        reader.schema().metadata().get("generation"),
        Some(&"1".to_owned())
    );
    let batch = reader.next().ok_or("batch missing")??;
    let money = batch
        .column_by_name("realized_e16")
        .ok_or("money column")?
        .as_any()
        .downcast_ref::<StringArray>()
        .ok_or("typed decimal string")?;
    assert_eq!(money.value(0), (1_i128 << 100).to_string());
    let absent = batch.column_by_name("symbol").ok_or("symbol column")?;
    assert!(absent.is_null(0));
    drop(reader);
    assert_eq!(sink.publish(&original)?, 2);
    assert_eq!(std::fs::read(&first)?, bytes);
    assert_eq!(sink.publish(&original)?, 3);
    assert!(!first.exists());
    assert!(dir.path().join("capital/gen-2.arrow").is_file());
    assert!(dir.path().join("capital/gen-3.arrow").is_file());
    assert_eq!(std::fs::read_dir(dir.path().join("capital"))?.count(), 2);
    Ok(())
}
#[test]
fn budget_schema_and_watermark_refusal_preserve_last_good_generation() -> TestResult {
    let dir = tempfile::tempdir()?;
    let mut sink = writer(dir.path(), ReadModelPolicy::default())?;
    let original = projection()?;
    sink.publish(&original)?;
    let first = dir.path().join("capital/gen-1.arrow");
    let bytes = std::fs::read(&first)?;
    let mut wrong = original.clone();
    wrong.rows[0].insert("realized_e16".into(), json!(999));
    assert!(sink.publish(&wrong).is_err());
    sink.set_watermark(Watermark::W1);
    assert!(sink.publish(&original).is_err());
    assert_eq!(std::fs::read(&first)?, bytes);
    assert!(!dir.path().join("capital/gen-2.arrow").exists());
    drop(sink);
    let mut tight = writer(
        dir.path(),
        ReadModelPolicy {
            max_total_bytes: bytes.len() as u64,
            ..ReadModelPolicy::default()
        },
    )?;
    assert!(tight.publish(&original).is_err());
    assert_eq!(std::fs::read(first)?, bytes);
    Ok(())
}

#[test]
fn staging_peak_and_abandoned_bytes_count_before_old_generation_retirement() -> TestResult {
    let dir = tempfile::tempdir()?;
    let mut sink = writer(dir.path(), ReadModelPolicy::default())?;
    let original = projection()?;
    sink.publish(&original)?;
    sink.publish(&original)?;
    let first = dir.path().join("capital/gen-1.arrow");
    let second = dir.path().join("capital/gen-2.arrow");
    let bytes1 = std::fs::read(&first)?;
    let bytes2 = std::fs::read(&second)?;
    drop(sink);
    let mut tight = writer(
        dir.path(),
        ReadModelPolicy {
            max_total_bytes: (bytes1.len() + bytes2.len()) as u64,
            ..ReadModelPolicy::default()
        },
    )?;
    assert!(tight.publish(&original).is_err());
    assert_eq!(std::fs::read(&first)?, bytes1);
    assert_eq!(std::fs::read(&second)?, bytes2);
    assert!(!dir.path().join("capital/gen-3.arrow").exists());
    drop(tight);
    let staged = dir.path().join("capital/.gen-3-crash.staged");
    std::fs::write(&staged, &bytes1)?;
    let mut bounded = writer(
        dir.path(),
        ReadModelPolicy {
            max_total_bytes: (bytes1.len() + bytes2.len() + bytes1.len()) as u64,
            ..ReadModelPolicy::default()
        },
    )?;
    assert!(bounded.publish(&original).is_err());
    assert_eq!(std::fs::read(staged)?, bytes1);
    assert_eq!(std::fs::read(first)?, bytes1);
    assert_eq!(std::fs::read(second)?, bytes2);
    Ok(())
}
