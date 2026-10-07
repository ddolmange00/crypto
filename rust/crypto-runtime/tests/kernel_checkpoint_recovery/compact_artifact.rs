//! Original owned native cuts, authenticated v1/v2 files, and the next ordinary native minute.
use super::*;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_map::producers::StreamLimits;
use crypto_runtime::kernel::OwnedSymbolSource;
use crypto_runtime::kernel::snapshot::artifact::{
    read_kernel_checkpoint, read_kernel_checkpoint_bounded,
    read_kernel_checkpoint_with_companion_bounded,
};
use crypto_runtime::kernel::snapshot::{CapturedKernelState, KernelStateSections};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use serde::Serialize;

#[derive(Serialize)]
struct LegacyView<'a> {
    schema: &'static str,
    completed_steps: u64,
    last_cut: Option<&'a crypto_runtime::decision_tape::DecisionTapePosition>,
    sections: &'a KernelStateSections,
}
#[derive(Serialize)]
struct LegacyCompanionView<'a, C: Serialize> {
    schema: &'static str,
    completed_steps: u64,
    last_cut: Option<&'a crypto_runtime::decision_tape::DecisionTapePosition>,
    sections: &'a KernelStateSections,
    // The original companion writer serialized C directly, without an Option marker.
    companion: &'a C,
}
#[derive(Serialize)]
struct RefusedView<'a> {
    schema: &'static str,
    completed_steps: u64,
    last_cut: Option<&'a crypto_runtime::decision_tape::DecisionTapePosition>,
    sections: &'a [bool],
}
struct BarView<'a>(&'a crypto_domain::bar::BarFields);
impl Serialize for BarView<'_> {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        crypto_map::producers::serialize_bar_fields_artifact(self.0, serializer)
    }
}
struct LoadedBar(crypto_domain::bar::BarFields);
impl<'de> serde::Deserialize<'de> for LoadedBar {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        crypto_map::producers::deserialize_bar_fields_artifact(deserializer).map(Self)
    }
}
fn digest(captured: &CapturedKernelState) -> Fallible<Digest32> {
    Ok(canonical_digest(
        "crypto.test.NativeArtifactMigration.v1",
        captured.sections(),
    )?)
}
#[test]
fn original_owned_cut_legacy_and_compact_files_keep_canonical_state_and_cold_next_minute()
-> Fallible<()> {
    let mut config = synthetic_config()?;
    config.genesis_at = Ts(SYNTH_START + 120 * MINUTE);
    let minutes = (0..123)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.0, 102.0, 99.0, 101.0))
        .collect::<Fallible<Vec<_>>>()?;
    let create_source = || -> Fallible<OwnedSymbolSource<'_>> {
        Ok(OwnedSymbolSource {
            symbol: Symbol::BTC,
            book: synthetic_book(&minutes[..120])?,
            history_start: Ts(SYNTH_START),
            last_close: config.genesis_at,
            context: &EMPTY_CONTEXT,
            limits: StreamLimits {
                max_bars_per_tf: 256,
                max_zones: 128,
                max_revisions: 1024,
                max_live_members: 128,
            },
        })
    };
    let dir = tempfile::Builder::new()
        .prefix("original_native_artifact_migration_")
        .tempdir()?;
    let ledger_path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(
        &config,
        vec![create_source()?],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&ledger_path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    let step = bar_step(&minutes[120])?;
    let tape_root = dir.path().join("tape");
    let mut tape = TapeWriter::open(
        &tape_root,
        TapeOptions {
            owner: LockOwner::current("original-native-artifact-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    tape.append(&encode_step(&step)?)?;
    kernel.step(&step.batch, &step.payloads)?;
    drop(tape);
    let tape_reader = TapeReader::open(&tape_root)?;
    let records = tape_reader.records().collect::<Result<Vec<_>, _>>()?;
    let end = records
        .last()
        .ok_or("original physical Tape tail")?
        .tape_seq;
    let position = decode_positioned_steps(&records, Some((1, end)), false)?
        .pop()
        .ok_or("original cut")?
        .position;
    let at = step.batch.decision_at;
    let captured = kernel.capture_full_state(at, limits().campaign)?;
    let expected = digest(&captured)?;
    let companion = "original bounded companion".to_string();
    let mut last_plain = None;
    for mode in ["legacy", "compact", "legacy_companion", "compact_companion"] {
        let file = match mode {
            "legacy" => crypto_store::checkpoint::write_checkpoint(
                dir.path(),
                "state",
                &LegacyView {
                    schema: "crypto.v3.KernelStateFile.v1",
                    completed_steps: 1,
                    last_cut: Some(&position),
                    sections: captured.sections(),
                },
                file_limits(),
            )?,
            "legacy_companion" => crypto_store::checkpoint::write_checkpoint(
                dir.path(),
                "state",
                &LegacyCompanionView {
                    schema: "crypto.v3.KernelStateCompanionFile.v1",
                    completed_steps: 1,
                    last_cut: Some(&position),
                    sections: captured.sections(),
                    companion: &companion,
                },
                file_limits(),
            )?,
            "compact" => {
                captured.write_file(dir.path(), "state", 1, Some(&position), file_limits())?
            }
            "compact_companion" => captured.write_file_with_companion(
                dir.path(),
                "state",
                1,
                Some(&position),
                &companion,
                file_limits(),
            )?,
            _ => return Err("fixture mode".into()),
        };
        kernel.record_checkpoint(file, at)?;
        let reader = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?;
        let seq = reader.verify()?.last_seq;
        if mode.ends_with("companion") {
            let loaded = read_kernel_checkpoint_with_companion_bounded::<String>(
                dir.path(),
                &reader,
                seq,
                config.run_key,
                file_limits(),
                limits().owner,
            )
            .map_err(|error| format!("{mode} artifact decode: {error}"))?;
            assert_eq!(loaded.companion(), &companion);
            assert_eq!(digest(loaded.kernel().captured())?, expected, "{mode}");
        } else {
            let loaded = read_kernel_checkpoint_bounded(
                dir.path(),
                &reader,
                seq,
                config.run_key,
                file_limits(),
                limits().owner,
            )
            .map_err(|error| format!("{mode} artifact decode: {error}"))?;
            assert_eq!(digest(loaded.captured())?, expected, "{mode}");
            let mut restored = Kernel::restore_captured_owned_state(
                &config,
                vec![create_source()?],
                loaded.into_captured(),
                &reader,
                seq,
                limits(),
            )
            .map_err(|error| format!("{mode} native owner restore: {error}"))?;
            let next = bar_step(&minutes[121])?;
            let mut reference = Kernel::create_owned(&config, vec![create_source()?], None)?;
            reference.step(&step.batch, &step.payloads)?;
            assert_eq!(
                restored.step(&next.batch, &next.payloads)?,
                reference.step(&next.batch, &next.payloads)?,
                "{mode}"
            );
            assert_eq!(
                restored.state().build_summary(),
                reference.state().build_summary(),
                "{mode} next minute"
            );
            assert_eq!(
                restored.chain(),
                reference.chain(),
                "{mode} next minute chain"
            );
            assert_eq!(
                serde_json::to_vec(
                    &restored.capture_owned_history_snapshot(next.batch.decision_at)?
                )?,
                serde_json::to_vec(
                    &reference.capture_owned_history_snapshot(next.batch.decision_at)?
                )?,
                "{mode} next minute full history"
            );
            last_plain = Some(seq);
        }
        // The authenticated bytes cannot mint a DTO beyond the caller's owner allocation.
        let too_small = SnapshotLimits {
            max_entries: 1,
            ..limits().owner
        };
        if mode.ends_with("companion") {
            assert!(
                read_kernel_checkpoint_with_companion_bounded::<String>(
                    dir.path(),
                    &reader,
                    seq,
                    config.run_key,
                    file_limits(),
                    too_small
                )
                .is_err(),
                "{mode}"
            );
        } else {
            assert!(
                read_kernel_checkpoint_bounded(
                    dir.path(),
                    &reader,
                    seq,
                    config.run_key,
                    file_limits(),
                    too_small
                )
                .is_err(),
                "{mode}"
            );
        }
    }
    assert_eq!(
        digest(&captured)?,
        expected,
        "artifact writes cannot mutate canonical capture"
    );
    let reader = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?;
    let seq = last_plain.ok_or("compact plain anchor")?;
    let mut small = file_limits();
    small.max_text_bytes = 1;
    assert!(read_kernel_checkpoint(dir.path(), &reader, seq, config.run_key, small).is_err());
    for (schema, sections) in [
        ("crypto.v3.KernelStateFile.v3", &[][..]),
        ("crypto.v3.KernelStateFile.v2", &[][..]),
        ("crypto.v3.KernelStateFile.v2", &[false][..]),
    ] {
        let file = crypto_store::checkpoint::write_checkpoint(
            dir.path(),
            "state",
            &RefusedView {
                schema,
                completed_steps: 1,
                last_cut: Some(&position),
                sections,
            },
            file_limits(),
        )?;
        kernel.record_checkpoint(file, at)?;
        let seq = reader.verify()?.last_seq;
        assert!(
            read_kernel_checkpoint(dir.path(), &reader, seq, config.run_key, file_limits())
                .is_err(),
            "authenticated but unsupported version/arity/type must not restore an owner"
        );
    }
    let mut fields = minutes[120].clone().into_fields();
    fields.volume.0 = i128::MAX;
    fields.bar_source_revision = u32::MAX;
    fields.late = true;
    let mut observation = crypto_store::checkpoint::CheckpointEncodingObservation::default();
    let file = crypto_store::checkpoint::write_checkpoint_observed(
        dir.path(),
        "bar_state",
        &BarView(&fields),
        file_limits(),
        &mut observation,
    )?;
    let LoadedBar(restored) =
        crypto_store::checkpoint::read_checkpoint(dir.path(), &file, file_limits())?;
    assert_eq!(
        restored, fields,
        "compact typed bar retains original i128, revision and late bits"
    );
    assert_eq!(observation.accepted.integer128_bytes, 16);
    assert_eq!(observation.accepted.variable_bytes, 16);
    let mut small = file_limits();
    small.max_text_bytes = 15;
    assert!(
        crypto_store::checkpoint::read_checkpoint::<LoadedBar>(dir.path(), &file, small).is_err()
    );
    assert!(
        crypto_store::checkpoint::write_checkpoint(
            dir.path(),
            "bar_state",
            &BarView(&fields),
            small
        )
        .is_err()
    );
    Ok(())
}
