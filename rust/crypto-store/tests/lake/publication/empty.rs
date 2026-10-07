//! An empty original interval authenticates bounded metadata without inventing row evidence.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_store::lake::PublicationHistorySnapshot;

#[test]
fn genuine_empty_publication_window_keeps_no_facts_and_rejects_forged_rows_or_source() -> TestResult
{
    let f = fixture()?;
    let before = files(&f.lake.lake)?;
    let mut empty = request(&f.lake);
    empty.window.t1_us = empty.window.t0_us;
    empty.cutoff_us = FEB_01;
    empty.budget.max_rows = 0;
    let guard = DenyWindow {
        symbol: Symbol::BTC,
        t0: FEB_01,
        t1: FEB_01 + MINUTE,
    };
    // No market row interval is read, including existing parts spanning this instant.
    let history = PublicationHistory::load(&empty, &guard)?;
    assert_eq!(history.lake_root(), fs::canonicalize(&f.lake.lake)?);
    assert_eq!(history.window(), empty.window);
    assert_eq!(history.read_mark(Symbol::BTC, FEB_01), None);
    assert_eq!(history.read_trade(Symbol::BTC, FEB_01), None);
    assert!(history.assess_buffered_bar(Symbol::BTC, &f.bar).is_err());
    let limits = SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 100_000,
    };
    let snapshot = history.capture_snapshot_checked(limits)?;
    snapshot.validate_checked(FEB_01, limits)?;
    let restored: PublicationHistorySnapshot =
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?;
    restored.validate_checked(FEB_01, limits)?;
    history.validate_checkpoint_history(&restored)?;
    // An empty-window DTO cannot smuggle a positive row from a valid nonempty native history.
    let full = PublicationHistory::load(&request(&f.lake), &AllowAll)?;
    let mut forged = serde_json::to_value(full.capture_snapshot_checked(limits)?)?;
    forged["window"] = serde_json::to_value(empty.window)?;
    let forged: PublicationHistorySnapshot = serde_json::from_value(forged)?;
    assert!(forged.validate_checked(NOW, limits).is_err());
    assert!(PublicationHistory::load(&request(&f.lake), &guard).is_err());
    for case in 0..5 {
        let mut refused = request(&f.lake);
        refused.window = empty.window;
        match case {
            0 => refused.window.t0_us += 1,
            1 => refused.window.t1_us -= 1,
            2 => refused.budget.max_files = 0,
            3 => refused.budget.max_jobs = 0,
            _ => refused.budget.max_bytes = 1,
        }
        assert!(
            PublicationHistory::load(&refused, &AllowAll).is_err(),
            "case {case}"
        );
    }
    assert_eq!(files(&f.lake.lake)?, before);
    let missing = f.lake.lake.join("missing-native-root");
    let missing = PublicationRequest {
        lake_root: &missing,
        ..empty
    };
    assert!(PublicationHistory::load(&missing, &AllowAll).is_err());
    fs::write(f.lake.manifest_path(), b"invalid native manifest")?;
    let corrupted = files(&f.lake.lake)?;
    assert!(PublicationHistory::load(&empty, &AllowAll).is_err());
    assert_eq!(files(&f.lake.lake)?, corrupted);
    Ok(())
}
