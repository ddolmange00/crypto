//! Refusing any authenticated read boundary cannot produce a shorter successfully opened Tape.
use super::*;
use crypto_store::checkpoint::CheckpointReadControl;
use std::sync::{
    Arc,
    atomic::{AtomicBool, AtomicUsize, Ordering},
};

pub(super) fn probe(stop_at: usize) -> (CheckpointReadControl, Arc<AtomicUsize>) {
    let calls = Arc::new(AtomicUsize::new(0));
    let count = calls.clone();
    (
        CheckpointReadControl::new(move || {
            // Deliberately refuses only once. The decoder must not swallow this as a torn tail.
            if count.fetch_add(1, Ordering::Relaxed) == stop_at {
                Err(std::io::Error::other("injected Tape read stop"))
            } else {
                Ok(())
            }
        }),
        calls,
    )
}

#[test]
fn interruption_never_accepts_a_shorter_active_prefix_and_releases_writer_lease() -> TestResult {
    let dir = TempDir::new()?;
    let mut writer = open(dir.path())?;
    writer.append(&records(H13, 1, 3)?)?;
    let expected = writer.prefix()?;
    let next = writer.next_seq();
    writer.close()?;
    let files: Vec<_> = crypto_store::tape::list_segments(dir.path())?
        .into_iter()
        .map(|(_, path)| Ok((path.clone(), fs::read(path)?)))
        .collect::<Result<_, std::io::Error>>()?;
    let (control, calls) = probe(usize::MAX);
    let writer = TapeWriter::open_controlled(
        dir.path(),
        options(TapePolicy::default(), 9 * GIB),
        &control,
    )?;
    assert_eq!(writer.prefix()?, expected);
    assert_eq!(writer.next_seq(), next);
    writer.close()?;
    for stop_at in 0..calls.load(Ordering::Relaxed) {
        let (control, _) = probe(stop_at);
        assert!(
            TapeWriter::open_controlled(
                dir.path(),
                options(TapePolicy::default(), 9 * GIB),
                &control
            )
            .is_err(),
            "probe {stop_at} was swallowed as ordinary EOF/torn data"
        );
        for (path, bytes) in &files {
            assert_eq!(fs::read(path)?, *bytes);
        }
        let reopened = open(dir.path())?;
        assert_eq!(reopened.prefix()?, expected);
        assert_eq!(reopened.next_seq(), next);
    }
    Ok(())
}

#[test]
fn finished_writer_does_not_keep_startup_stop_and_explicit_reader_stop_is_terminal() -> TestResult {
    let dir = TempDir::new()?;
    let stopped = Arc::new(AtomicBool::new(false));
    let observed = stopped.clone();
    let control = CheckpointReadControl::new(move || {
        if observed.load(Ordering::Relaxed) {
            Err(std::io::Error::other("stop"))
        } else {
            Ok(())
        }
    });
    let mut writer = TapeWriter::open_controlled(
        dir.path(),
        options(TapePolicy::default(), 9 * GIB),
        &control,
    )?;
    stopped.store(true, Ordering::Relaxed);
    writer.append(&records(H13, 1, 2)?)?;
    assert_eq!(writer.next_seq(), 3);
    assert!(
        writer
            .with_locked_reader_controlled(&control, |_| ())
            .is_err()
    );
    let count =
        writer.with_locked_reader(|reader| reader.records().collect::<Result<Vec<_>, _>>())??;
    assert_eq!(count.len(), 2);
    writer.close()?;
    let (control, _) = probe(0);
    let reader = TapeReader::open(dir.path())?.with_read_control(&control);
    let mut records = reader.records();
    assert!(records.next().ok_or("missing refusal")?.is_err());
    assert!(records.next().is_none());
    // New iterators over this same refused view cannot revive its read authority.
    assert!(
        reader
            .records()
            .next()
            .ok_or("missing latched refusal")?
            .is_err()
    );
    Ok(())
}
