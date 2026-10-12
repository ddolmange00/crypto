//! Release only old producer revisions; current source facts and original identities survive
//! immutable readers, empty cuts, physical checkpoints and subsequent finalized arrivals.
use super::*;
use crypto_store::checkpoint::{CheckpointLimits, read_checkpoint_with_seed, write_checkpoint};

#[test]
fn current_seed_keeps_original_capacity_without_accumulating_rebuildable_revisions() -> TestResult {
    let fixture = SwingFixture::load()?;
    let policy = vp_policy();
    let at = fixture.close(42);
    let mut full = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
    let expected = full.apply_closed(&fixture.bars, at)?;
    let mut bounded = limits();
    bounded.max_revisions = full.measure_book().zones;
    assert!(full.measure_book().revisions > bounded.max_revisions);
    let mut cumulative = MapStream::new(Symbol::BTC, tenths(1), &policy, bounded)?;
    assert!(cumulative.apply_closed(&fixture.bars, at).is_err());
    assert!(
        cumulative
            .apply_closed_current(&[], Ts(at.0 + HOUR))
            .is_err()
    );
    let mut current = MapStream::new(Symbol::BTC, tenths(1), &policy, bounded)?;
    let actual = current.apply_closed_current(&fixture.bars, at)?;
    assert_current_facts(&expected, &actual);
    assert_eq!(current.measure_book().revisions, bounded.max_revisions);
    // The distinct bar capacity is still enforced; current-only is not a general bound bypass.
    bounded.max_bars_per_tf = fixture.bars.len() - 1;
    let mut too_many_bars = MapStream::new(Symbol::BTC, tenths(1), &policy, bounded)?;
    assert!(
        too_many_bars
            .apply_closed_current(&fixture.bars, at)
            .is_err()
    );
    Ok(())
}

#[test]
fn current_only_stream_history_cannot_replace_cumulative_replay_history() -> TestResult {
    use crypto_map::producers::MapReplay;
    let fixture = SwingFixture::load()?;
    let policy = vp_policy();
    let at = fixture.close(38);
    let bars = closed_by(&fixture.bars, at)?;
    let input = input(
        at,
        MapBars {
            h4: bars,
            ..no_bars()
        },
    );
    let mut replay = MapReplay::load(&input, &policy)?;
    let expected = replay.apply_through(at)?;
    let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
    stream.apply_closed(bars, at)?;
    stream.retain_current_revisions()?;
    assert_current_facts(&expected, &stream.read_restored_facts()?.ok_or("cut")?);
    let compact = serde_json::to_value(stream.capture_snapshot_checked(at)?)?;
    let mut changed = serde_json::to_value(replay.capture_snapshot_checked(at)?)?;
    changed["book"] = compact["book"].clone();
    let error = MapReplay::restore_snapshot_checked(
        serde_json::from_value(changed)?,
        &input,
        &policy,
        at,
        budget(),
    )
    .err()
    .ok_or("borrowed replay accepted a current-only history")?;
    assert!(
        error
            .to_string()
            .contains("requires cumulative revision history"),
        "{error}"
    );
    Ok(())
}

fn budget() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1_000_000,
    }
}

fn artifact_limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 8 << 20,
        max_frame_bytes: 1 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 1_000_000,
        max_text_bytes: 4 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    }
}

fn assert_current_facts(expected: &PitFacts, actual: &PitFacts) {
    assert_eq!(actual.symbol(), expected.symbol());
    assert_eq!(actual.decision_at(), expected.decision_at());
    assert_eq!(actual.unscaled(), expected.unscaled());
    assert_eq!(
        format!("{:?}", actual.members()),
        format!("{:?}", expected.members())
    );
    assert_eq!(actual.zones().len(), expected.zones().len());
    for (a, e) in actual.zones().iter().zip(expected.zones()) {
        assert_eq!((a.level_id(), a.producer()), (e.level_id(), e.producer()));
        assert_eq!(
            format!("{:?}", a.revision_at(actual.decision_at())),
            format!("{:?}", e.revision_at(expected.decision_at())),
            "current identity, geometry, held state and reactions"
        );
    }
}

fn restore<'a>(
    snapshot: MapStreamSnapshot,
    policy: &'a MapPolicy,
    at: Ts,
) -> Result<MapStream<'a>, Box<dyn std::error::Error>> {
    Ok(MapStream::restore_snapshot_checked(
        snapshot,
        Symbol::BTC,
        tenths(1),
        policy,
        limits(),
        at,
        budget(),
    )?)
}

fn assert_retained_continuation(bars: MapBars<'_>, policy: &MapPolicy, cuts: &[Ts]) -> TestResult {
    let directory = tempfile::tempdir()?;
    let mut full = MapStream::new(Symbol::BTC, tenths(1), policy, limits())?;
    let mut retained = MapStream::new(Symbol::BTC, tenths(1), policy, limits())?;
    let mut restored = MapStream::new(Symbol::BTC, tenths(1), policy, limits())?;
    let mut old_readers = Vec::new();
    let mut previous = None;
    let mut released = false;
    for at in cuts {
        let prefix = truncate(&bars, *at)?;
        let mut arrivals = Vec::new();
        for series in [prefix.mo1, prefix.w1, prefix.d1, prefix.h4, prefix.h1] {
            for bar in series {
                if previous.is_none_or(|last| bar.close_time().is_ok_and(|close| close > last)) {
                    arrivals.push(bar.clone());
                }
            }
        }
        retained.retain_current_revisions()?;
        restored.retain_current_revisions()?;
        let expected = full.apply_closed(&arrivals, *at)?;
        let actual = retained.apply_closed(&arrivals, *at)?;
        let resumed = restored.apply_closed(&arrivals, *at)?;
        assert_current_facts(&expected, &actual);
        assert_eq!(format!("{actual:?}"), format!("{resumed:?}"));
        // Keep a pre-compaction reader alive while the owner frees its prefix via COW.
        old_readers.push((actual.clone(), format!("{actual:?}")));
        let before = retained.measure_book().revisions;
        retained.retain_current_revisions()?;
        restored.retain_current_revisions()?;
        assert_eq!(
            retained.measure_book().revisions,
            retained.measure_book().zones
        );
        released |= before > retained.measure_book().revisions;
        let current = retained.read_restored_facts()?.ok_or("current cut")?;
        assert_current_facts(&expected, &current);
        let saved = retained.capture_snapshot_checked(*at)?;
        let canonical = serde_json::to_vec(&saved)?;
        assert_eq!(
            canonical,
            serde_json::to_vec(&restored.capture_snapshot_checked(*at)?)?
        );
        // Every other mutable owner field (including source bars, ATR, cursors and scheduled
        // retirements) remains byte-identical to cumulative production at this cut.
        let mut source = serde_json::to_value(full.capture_snapshot_checked(*at)?)?;
        let mut compact = serde_json::to_value(&saved)?;
        source["book"]["lineages"] = serde_json::Value::Null;
        compact["book"]["lineages"] = serde_json::Value::Null;
        assert_eq!(source, compact);
        let artifact = serde_json::to_vec(&Artifact(&saved))?;
        for (wire, native) in [(&canonical, true), (&artifact, false)] {
            let owner = restore(decode_bounded(wire, budget(), native)?, policy, *at)?;
            assert_eq!(
                canonical,
                serde_json::to_vec(&owner.capture_snapshot_checked(*at)?)?
            );
        }
        // The authenticated Arrow/ZSTD decoder must accept the new suffix encoding too.
        // The next cut actually consumes this fresh physical owner, not a retained test clone.
        let pointer = write_checkpoint(
            directory.path(),
            "checkpoints",
            &Artifact(&saved),
            artifact_limits(),
        )?;
        let decoded = read_checkpoint_with_seed(
            directory.path(),
            &pointer,
            artifact_limits(),
            BoundedStream(budget(), false),
        )?;
        restored = restore(decoded, policy, *at)?;
        assert_eq!(
            canonical,
            serde_json::to_vec(&restored.capture_snapshot_checked(*at)?)?
        );
        if Some(at) == cuts.last() {
            let full_snapshot = full.capture_snapshot_checked(*at)?;
            let original = write_checkpoint(
                directory.path(),
                "checkpoints",
                &Artifact(&full_snapshot),
                artifact_limits(),
            )?;
            eprintln!(
                "revision retention: full_revisions={} retained_revisions={} full_json_bytes={} retained_json_bytes={} full_cp_bytes={} retained_cp_bytes={}",
                full.measure_book().revisions,
                retained.measure_book().revisions,
                serde_json::to_vec(&full_snapshot)?.len(),
                canonical.len(),
                original.bytes,
                pointer.bytes,
            );
        }
        previous = Some(*at);
    }
    assert!(released, "fixture must release actual historical revisions");
    for (facts, expected) in old_readers {
        assert_eq!(
            format!("{facts:?}"),
            expected,
            "already issued reader changed"
        );
    }
    Ok(())
}

#[test]
fn retained_revisions_keep_current_map_across_gaps_and_physical_restart() -> TestResult {
    let fixture = SwingFixture::load()?;
    let h1 = build_bars(Tf::H1, day(2026, 9, 21)?, &VP_ROWS)?;
    let PeriodBars { d1, w1, mo1 } = period_bars()?;
    for missing in [None, Some(34)] {
        let h4: Vec<_> = fixture
            .bars
            .iter()
            .enumerate()
            .filter(|(i, _)| Some(*i) != missing)
            .map(|(_, b)| b.clone())
            .collect();
        assert_retained_continuation(
            MapBars {
                mo1: &mo1,
                w1: &w1,
                d1: &d1,
                h4: &h4,
                h1: &h1,
                m15: &[],
            },
            &vp_policy(),
            &[29, 30, 33, 35, 36, 38, 40, 42].map(|i| fixture.close(i)),
        )?;
    }
    Ok(())
}

#[test]
fn retained_revisions_preserve_empty_cut_dissolution_and_naked_poc_expiry() -> TestResult {
    let start = day(2026, 9, 22)?;
    let d1 = build_bars(
        Tf::D1,
        day(2026, 9, 20)?,
        &[
            ([1000, 1050, 950, 1000], 1),
            ([1000, 1040, 980, 1020], 1),
            ([1020, 1040, 1000, 1005], 1),
        ],
    )?;
    let mut rows = vec![([1020, 1040, 1000, 1010], 4)];
    rows.extend([([1005, 1010, 1000, 1005], 10); 23]);
    rows.extend([([1020, 1030, 1020, 1025], 1); 3]);
    let h1 = build_bars(Tf::H1, start, &rows)?
        .into_iter()
        .enumerate()
        .filter(|(index, _)| *index != 25)
        .map(|(_, b)| b)
        .collect::<Vec<_>>();
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    policy.vp_bins = 4;
    assert_retained_continuation(
        MapBars {
            d1: &d1,
            h1: &h1,
            ..no_bars()
        },
        &policy,
        &[23, 24, 25, 26, 27, 48].map(|hours| Ts(start.0 + hours * HOUR)),
    )
}
