//! Cancellation at every observed read boundary discards the whole mixed-source candidate.
use super::*;
use crypto_store::checkpoint::CheckpointReadControl;
use std::sync::{
    Arc,
    atomic::{AtomicBool, AtomicUsize, Ordering},
};

#[test]
fn cancellation_during_original_publication_read_never_returns_partial_evidence() -> TestResult {
    let f = fixture()?;
    let before = files(&f.lake.lake)?;
    let count = Arc::new(AtomicUsize::new(0));
    let measured = Arc::clone(&count);
    let control = CheckpointReadControl::new(move || {
        measured.fetch_add(1, Ordering::Relaxed);
        Ok(())
    });
    let baseline = PublicationHistory::load_for_capture_controlled(
        &request(&f.lake),
        &AllowAll,
        "publication-test",
        0,
        &control,
    )?;
    assert_eq!(baseline.read_bar(Symbol::BTC, FEB_01), Some(&f.bar));
    assert_eq!(baseline.read_mark(Symbol::BTC, FEB_01), Some(&f.mark));
    assert_eq!(baseline.read_trade(Symbol::BTC, FEB_01), Some(&f.trade));
    drop(baseline);
    let boundaries = count.load(Ordering::Relaxed);
    assert!(boundaries > 0);
    // Fault injection adapts to the actual traversal; no implementation-specific call count
    // is pinned. Every prefix, including physical read/EOF after selected rows, must refuse.
    for stop_at in 1..=boundaries {
        let count = AtomicUsize::new(0);
        let control = CheckpointReadControl::new(move || {
            if count.fetch_add(1, Ordering::Relaxed) + 1 >= stop_at {
                Err(std::io::Error::new(
                    std::io::ErrorKind::Interrupted,
                    "publication stop requested",
                ))
            } else {
                Ok(())
            }
        });
        let result = PublicationHistory::load_for_capture_controlled(
            &request(&f.lake),
            &AllowAll,
            "publication-test",
            0,
            &control,
        );
        let error = result
            .err()
            .ok_or("cancelled load returned a positive history")?;
        assert!(
            error.to_string().contains("publication stop requested"),
            "{error}"
        );
    }
    assert_eq!(files(&f.lake.lake)?, before);

    let cancelled = Arc::new(AtomicBool::new(false));
    let checked = Arc::clone(&cancelled);
    let control = CheckpointReadControl::new(move || {
        if checked.load(Ordering::Relaxed) {
            Err(std::io::Error::other("post-load stop"))
        } else {
            Ok(())
        }
    });
    let history = PublicationHistory::load_for_capture_controlled(
        &request(&f.lake),
        &AllowAll,
        "publication-test",
        0,
        &control,
    )?;
    cancelled.store(true, Ordering::Relaxed);
    // Finished positive evidence does not retain an execution control or change its identity.
    assert_eq!(
        history.assess_buffered_bar(Symbol::BTC, &f.bar)?,
        PublicationDisposition::AlreadyPublished
    );
    assert_eq!(
        history.assess_buffered_mark(Symbol::BTC, &f.mark)?,
        PublicationDisposition::AlreadyPublished
    );
    assert_eq!(
        history.assess_buffered_trade(Symbol::BTC, &f.trade)?,
        PublicationDisposition::AlreadyPublished
    );
    assert_eq!(files(&f.lake.lake)?, before);
    Ok(())
}
