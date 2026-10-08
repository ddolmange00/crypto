//! Actual receipt/LATE seed tail, immutable original source, and authenticated cold suffix.
use super::*;
use crypto_runtime::decision_tape::{PositionedTapeReader, encode_step};
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::snapshot::KernelSnapshotLimits;
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::recovery::full_state::{
    CheckpointRecovery, recover_owned_kernel_from_checkpoint,
};
use crypto_shadow::protection::ProtectionSnapshotLimits;
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, LockOwner, Watermark};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};

fn source(missing: i64) -> Fallible<OwnedSymbolSource<'static>> {
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    for minute in -240..-missing {
        book.apply_minute(candle(minute)?)?;
    }
    Ok(OwnedSymbolSource {
        symbol: Symbol::BTC,
        book,
        history_start: Ts(SYNTH_START - 240 * MINUTE),
        last_close: Ts(SYNTH_START),
        context: &EMPTY_CONTEXT,
        limits: limits(),
    })
}

fn late(minute: i64) -> Fallible<Bar> {
    let mut fields = candle(minute)?.into_fields();
    fields.late = true;
    Ok(Bar::try_from(fields)?)
}

fn file_limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 64 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 1_000_000,
        max_text_bytes: 32 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    }
}

fn snapshot_limits() -> KernelSnapshotLimits {
    KernelSnapshotLimits {
        owner: SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
        },
        campaign: CampaignSnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
            protection: ProtectionSnapshotLimits {
                max_pending_minutes: 4096,
                max_line_history: 4096,
                max_filled_versions: 4096,
            },
        },
    }
}

#[test]
fn exact_late_seed_tail_and_delta_suffix_recover_from_original_zero_cut() -> Fallible<()> {
    let config = kernel_fixture::synthetic_config()?;
    let root = tempfile::tempdir()?;
    let path = root.path().join("ledger.sqlite3");
    let tape_root = root.path().join("tape");
    let mut original = Kernel::create_owned(
        &config,
        vec![source(1)?],
        Some(Box::new(WriterSink {
            writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    assert_eq!(
        original.read_native_minute_tails(),
        std::collections::BTreeMap::from([(Symbol::BTC, Some(Ts(SYNTH_START - MINUTE))),])
    );
    // Kernel's resident capability additionally requires all CORE5 owners; this BTC fixture
    // inspects the individual checked original owner below.
    assert!(!original.read_seed_tail_reconstruction_ready());
    let seed = original.capture_owned_history_snapshot(Ts(SYNTH_START))?;
    let initial = &seed.symbols[0];
    assert_eq!(initial.schema, "crypto.v3.OwnedHistorySnapshot.v2");
    assert_eq!(
        serde_json::to_value(&initial.stream)?["at"],
        serde_json::to_value(Some(Ts(SYNTH_START - MINUTE)))?
    );
    assert_eq!(initial.seed_native_tail, Some(Ts(SYNTH_START - MINUTE)));
    assert!(!initial.seed_tail_consumed);
    let original_binding = initial.source_binding;
    let initial_file = original
        .capture_full_state(Ts(SYNTH_START), snapshot_limits().campaign)?
        .write_file(root.path(), "state", 0, None, file_limits())?;
    original.record_checkpoint(initial_file, Ts(SYNTH_START))?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = reader.verify()?.last_seq;
    let mut tape = TapeWriter::open(
        &tape_root,
        TapeOptions {
            owner: LockOwner::current("owned-seed-tail-fixture"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let receipt = Ts(SYNTH_START + MINUTE);
    let first = kernel_fixture::bars_step(receipt, &[late(-1)?])?;
    assert!(
        first
            .batch
            .events
            .iter()
            .all(|event| event.available_at == receipt)
    );
    tape.append(&encode_step(&first)?)?;
    let rows = original.step(&first.batch, &first.payloads)?;
    assert!(rows.iter().all(|row| row.available_at == receipt));
    assert!(!rows.iter().any(|row| matches!(
        row.kind,
        K::EntryIntent | K::CapitalReserved | K::ShadowOrderCreated | K::CampaignOpened
    )));
    assert!(!original.read_seed_tail_reconstruction_ready());
    let admitted = original.capture_owned_history_snapshot(receipt)?;
    assert_eq!(admitted.symbols[0].source_binding, original_binding);
    assert!(admitted.symbols[0].seed_tail_consumed);
    let admitted_wire = serde_json::to_vec(&admitted)?;
    original.restore_owned_history_snapshot_checked(
        admitted.clone(),
        receipt,
        snapshot_limits().owner,
    )?;
    let mut erased_late = admitted.clone();
    erased_late.symbols[0]
        .book
        .aggregator
        .minutes
        .iter_mut()
        .find(|bar| bar.open_time == Ts(SYNTH_START - MINUTE))
        .ok_or("actual admitted tail minute")?
        .late = false;
    assert!(
        original
            .restore_owned_history_snapshot_checked(erased_late, receipt, snapshot_limits().owner,)
            .is_err()
    );
    assert_eq!(
        serde_json::to_vec(&original.capture_owned_history_snapshot(receipt)?)?,
        admitted_wire
    );
    for tf in [Tf::H1, Tf::H4] {
        let bar = admitted.symbols[0]
            .book
            .series
            .iter()
            .find(|series| series.tf == tf)
            .and_then(|series| series.bars.last())
            .ok_or("reconstructed native TF bar")?;
        assert_eq!(tf.bar_close(bar.open_time)?, Ts(SYNTH_START));
        assert!(bar.finalized);
    }
    let delayed = kernel_fixture::bars_step(Ts(SYNTH_START + 2 * MINUTE), &[late(0)?, late(1)?])?;
    tape.append(&encode_step(&delayed)?)?;
    original.step(&delayed.batch, &delayed.payloads)?;
    // Four new H1 closes and one new H4 close use ordinary delta history after the seed tail.
    for minute in 2..240 {
        let next = kernel_fixture::bar_step(&candle(minute)?)?;
        tape.append(&encode_step(&next)?)?;
        original.step(&next.batch, &next.payloads)?;
    }
    let end_at = Ts(SYNTH_START + 240 * MINUTE);
    let expected = serde_json::to_vec(
        original
            .capture_full_state(end_at, snapshot_limits().campaign)?
            .sections(),
    )?;
    let expected_chain = *original.chain();
    tape.close()?;
    drop(original);
    let tape = TapeReader::open(&tape_root)?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|row| row.tape_seq))?;
    let ledger_before = reader.verify()?;
    let mut cold = recover_owned_kernel_from_checkpoint(
        &config,
        vec![source(1)?],
        &CheckpointRecovery {
            read_control: Default::default(),
            ledger: &reader,
            checkpoint_root: root.path(),
            checkpoint_seq,
            tape: &tape,
            tape_range: Some((1, end)),
            artifact_limits: file_limits(),
            kernel_limits: snapshot_limits(),
        },
    )?;
    assert_eq!(
        cold.completed_steps, 0,
        "zero-effect cuts remain native WAL, not a durable economic suffix"
    );
    assert_eq!(
        reader.verify()?,
        ledger_before,
        "strict cold restore never writes the ledger"
    );
    let wal_tape = TapeWriter::open(
        &tape_root,
        TapeOptions {
            owner: LockOwner::current("owned-seed-tail-wal-fixture"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    assert_eq!(wal_tape.prefix()?, cold.verified_tape_prefix());
    assert_eq!(wal_tape.next_seq(), end + 1);
    let writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
    assert_eq!(writer.tail(), cold.verified_ledger_tail());
    cold.kernel.replace_sink(Some(Box::new(WriterSink {
        writer,
        watermark: Watermark::W0,
    })));
    let applied_before = cold.completed_steps;
    let last_before = cold.last_cut.clone();
    let range = cold.verified_tape_range();
    let prefix = cold.verified_tape_prefix();
    // Non-live native WAL replay only: original positioned cuts strictly after the cold
    // cursor, under the same physical writer lock. This is not live recorder adoption.
    let replayed = wal_tape.with_locked_reader(|source| -> Fallible<u64> {
        let mut cuts = PositionedTapeReader::new(source.records(), range, true)?;
        let mut observed = 0u64;
        let mut replayed = 0u64;
        for cut in cuts.by_ref() {
            let cut = cut?;
            observed += 1;
            if observed <= applied_before {
                if observed == applied_before {
                    assert_eq!(Some(&cut.position), last_before.as_ref());
                }
                continue;
            }
            cold.kernel.step(&cut.step.batch, &cut.step.payloads)?;
            replayed += 1;
        }
        assert_eq!(cuts.verified_prefix(), Some(prefix));
        Ok(replayed)
    })??;
    assert_eq!(applied_before + replayed, 240);
    assert_eq!(cold.kernel.confirmation().queued_rows, 0);
    assert!(cold.kernel.confirmation().failed.is_none());
    cold.kernel.replace_sink(None);
    assert_eq!(cold.kernel.chain(), &expected_chain);
    assert_eq!(
        serde_json::to_vec(
            cold.kernel
                .capture_full_state(end_at, snapshot_limits().campaign)?
                .sections()
        )?,
        expected
    );
    assert_eq!(
        reader.verify()?,
        ledger_before,
        "cold reconstruction never writes the ledger"
    );
    Ok(())
}

#[test]
fn seed_tail_capability_and_snapshot_are_exact_and_one_way() -> Fallible<()> {
    let config = kernel_fixture::synthetic_config()?;
    let create =
        || -> Fallible<Kernel<'_>> { Ok(Kernel::create_owned(&config, vec![source(1)?], None)?) };
    let original = create()?;
    let seed = original.capture_owned_history_snapshot(Ts(SYNTH_START))?;
    let wire = serde_json::to_vec(&seed)?;
    let mut imported = create()?;
    imported.restore_owned_history_snapshot_checked(
        seed.clone(),
        Ts(SYNTH_START),
        snapshot_limits().owner,
    )?;
    assert_eq!(
        serde_json::to_vec(&imported.capture_owned_history_snapshot(Ts(SYNTH_START))?)?,
        wire
    );
    for alteration in 0..3 {
        let mut invalid = seed.clone();
        match alteration {
            0 => invalid.symbols[0].seed_tail_consumed = true,
            1 => invalid.symbols[0].seed_native_tail = Some(Ts(SYNTH_START - 2 * MINUTE)),
            _ => invalid.symbols[0].schema = "crypto.v3.OwnedHistorySnapshot.v1".into(),
        }
        assert!(
            imported
                .restore_owned_history_snapshot_checked(
                    invalid,
                    Ts(SYNTH_START),
                    snapshot_limits().owner
                )
                .is_err()
        );
        assert_eq!(
            serde_json::to_vec(&imported.capture_owned_history_snapshot(Ts(SYNTH_START))?)?,
            wire
        );
    }
    for offered in [
        candle(-1)?,
        {
            let mut fields = late(-1)?.into_fields();
            fields.bar_source_revision = 1;
            Bar::try_from(fields)?
        },
        late(0)?,
    ] {
        let mut candidate = create()?;
        let step = kernel_fixture::bars_step(Ts(SYNTH_START + MINUTE), &[offered])?;
        assert!(candidate.step(&step.batch, &step.payloads).is_err());
        assert!(
            candidate
                .capture_owned_history_snapshot(Ts(SYNTH_START))
                .is_err()
        );
    }
    for missing in [0, 2] {
        let candidate = Kernel::create_owned(&config, vec![source(missing)?], None)?;
        assert!(
            candidate
                .capture_owned_history_snapshot(Ts(SYNTH_START))?
                .symbols[0]
                .seed_native_tail
                .is_none()
        );
    }
    let mut candidate = create()?;
    let first = kernel_fixture::bars_step(Ts(SYNTH_START + MINUTE), &[late(-1)?])?;
    candidate.step(&first.batch, &first.payloads)?;
    let mut rollback = seed;
    rollback.captured_at = Ts(SYNTH_START + MINUTE);
    assert!(
        candidate
            .restore_owned_history_snapshot_checked(
                rollback,
                Ts(SYNTH_START + MINUTE),
                snapshot_limits().owner
            )
            .is_err()
    );
    let repeated = kernel_fixture::bars_step(Ts(SYNTH_START + 2 * MINUTE), &[late(-1)?])?;
    assert!(
        candidate.step(&repeated.batch, &repeated.payloads).is_err(),
        "already consumed seed is never a revision path"
    );
    Ok(())
}
