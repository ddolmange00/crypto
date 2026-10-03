use super::*;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

fn header() -> Value {
    serde_json::json!({
        "schema": RUN_SCHEMA, "run_name": "fixture/BTC", "symbol": "BTC",
        "run_key": "11".repeat(32), "steps": 1,
        "engine_version": "crypto-runtime.kernel.v9", "tape_hash": "22".repeat(32),
        "package_set_hash": "33".repeat(32), "fingerprint_digest": "44".repeat(32),
        "capability_mask_hash": "55".repeat(32),
    })
}

fn records() -> Vec<Value> {
    vec![
        header(),
        serde_json::json!({
            "schema": SUMMARY_SCHEMA, "run_name": "fixture/BTC", "symbol": "BTC",
            "run_key": "11".repeat(32), "decision_hash": "66".repeat(32),
            "steps": 1, "transitions": 1, "days": 0, "campaigns_closed": 0,
            "campaigns_filled": 0, "fills": 0, "pyramids_posted": 0, "pyramids_filled": 0,
            "fees_e16": "0", "funding_e16": "0", "funding_settlements": 0,
            "funding_fallback_settlements": 0, "turnover_notional_e16": "0",
            "final_equity_e16": "10000", "bankrupt": false, "quarantined": [],
        }),
        serde_json::json!({
            "schema": FUNNEL_SCHEMA, "run_name": "fixture/BTC", "symbol": "BTC", "funnel": {},
        }),
    ]
}

fn write_records(path: &Path, records: &[Value]) -> Fallible<()> {
    let mut file = File::create(path)?;
    for record in records {
        serde_json::to_writer(&mut file, record)?;
        file.write_all(b"\n")?;
    }
    Ok(())
}

#[test]
fn matching_sealed_result_is_reusable_and_changed_identities_are_refused() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("result.jsonl");
    write_records(&path, &records())?;
    seal_completed_output(&path, "manifest-a")?;
    let original = std::fs::read(&path)?;
    let cached = read_completed_output(&path, "manifest-a")?;
    cached.validate_headers(&[header()])?;
    assert_eq!(cached.summaries[0].steps, 1);
    for field in [
        "engine_version",
        "tape_hash",
        "package_set_hash",
        "fingerprint_digest",
        "capability_mask_hash",
    ] {
        let mut changed = header();
        changed[field] = Value::from("different");
        assert!(cached.validate_headers(&[changed]).is_err(), "{field}");
    }
    assert!(read_completed_output(&path, "manifest-b").is_err());
    assert_eq!(std::fs::read(path)?, original, "refusal preserves evidence");
    Ok(())
}

#[test]
fn summary_presence_cannot_prove_completion() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("old.jsonl");
    let rows = records();
    write_records(&path, &rows)?;
    assert!(
        read_completed_output(&path, "manifest").is_err(),
        "old unsealed output"
    );
    write_records(&path, &rows[..2])?;
    assert!(
        seal_completed_output(&path, "manifest").is_err(),
        "missing funnel"
    );
    write_records(&path, &rows[1..2])?;
    assert!(
        seal_completed_output(&path, "manifest").is_err(),
        "summary alone"
    );
    Ok(())
}

#[test]
fn corruption_extra_records_and_torn_writes_are_not_reused() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("result.jsonl");
    write_records(&path, &records())?;
    seal_completed_output(&path, "manifest")?;
    let original = std::fs::read_to_string(&path)?;
    std::fs::write(&path, original.replace("10000", "20000"))?;
    assert!(read_completed_output(&path, "manifest").is_err());
    std::fs::write(&path, format!("{original}{{}}\n"))?;
    assert!(read_completed_output(&path, "manifest").is_err());
    std::fs::write(&path, original.trim_end())?;
    assert!(read_completed_output(&path, "manifest").is_err());
    Ok(())
}

#[test]
fn duplicate_summary_and_incomplete_second_run_cannot_be_sealed() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("result.jsonl");
    let mut rows = records();
    rows.insert(2, rows[1].clone());
    write_records(&path, &rows)?;
    assert!(seal_completed_output(&path, "manifest").is_err());
    let mut rows = records();
    rows.push(header());
    write_records(&path, &rows)?;
    assert!(seal_completed_output(&path, "manifest").is_err());
    Ok(())
}
