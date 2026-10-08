//! Isolated CORE5 boot plumbing; empty histories make no strategy acceptance claim.
#![cfg(feature = "live")]
mod kernel_fixture;
mod checkpoint_retirement_fixture;
#[path = "resident_bootstrap/checkpoint_retention.rs"]
mod checkpoint_retention;

use crypto_data::barrier::BarrierPolicy;
use crypto_domain::authority::KillMode;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_map::producers::StreamLimits;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::live::policy::LivePolicy;
use crypto_runtime::live::recorder::RecorderPolicy;
use crypto_runtime::live::recorder::inputs::DecisionInputPolicy;
use crypto_runtime::live::recorder::resident::{
    PreparedResident, ResidentGenesis, ResidentPolicy, ResidentSeed,
};
use crypto_runtime::replay::context::ContextSeries;
use crypto_runtime::replay::kernel_run::KernelRunSpec;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use kernel_fixture::{Fallible, MINUTE, SYNTH_START, open_ledger_writer};

#[test]
fn resident_absolute_report_path_is_confined_through_existing_ancestors() -> Fallible<()> {
    use crypto_runtime::live::recorder::resident::config::ResidentConfig;
    let root = tempfile::tempdir()?;
    let outside = tempfile::tempdir()?;
    let canonical = root.path().canonicalize()?;
    let relative = std::path::Path::new("lifecycle/report.json");
    let expected = canonical.join(relative);
    assert_eq!(
        ResidentConfig::validate_report_path(&canonical, &root.path().join(relative))?,
        expected
    );
    assert_eq!(
        ResidentConfig::validate_report_path(root.path(), relative)?,
        expected
    );
    assert_eq!(
        ResidentConfig::validate_report_path(root.path(), &expected)?,
        expected
    );
    assert!(
        ResidentConfig::validate_report_path(root.path(), &outside.path().join(relative)).is_err()
    );
    assert!(
        ResidentConfig::validate_report_path(root.path(), std::path::Path::new("../report.json"))
            .is_err()
    );
    assert!(!root.path().join("lifecycle").exists());
    assert!(!outside.path().join("lifecycle").exists());
    Ok(())
}

fn spec(root: &std::path::Path) -> Fallible<KernelRunSpec> {
    let mut spec = kernel_fixture::lake_spec("resident-isolated", SYNTH_START, 0, false);
    spec.symbols = CORE_SYMBOLS.to_vec();
    spec.lake_root = root.join("lake");
    let macro_dir = spec.lake_root.join("macro");
    std::fs::create_dir_all(&macro_dir)?;
    for (name, value) in [
        (
            "macro_calendar.v1.json",
            serde_json::json!({
                "schema":"crypto.v3.macro_calendar.v1", "coverage":{
                    "start_us":SYNTH_START - 1440 * MINUTE,
                    "end_us":SYNTH_START + 1440 * MINUTE
                }, "events":[]
            }),
        ),
        (
            "us_macro_daily.v1.json",
            serde_json::json!({
                "schema":"crypto.v3.us_macro_daily.v1", "series":[
                    {"id":"SP500","observations":[]}, {"id":"VIXCLS","observations":[]},
                    {"id":"DGS10","observations":[]}, {"id":"DTWEXBGS","observations":[]}
                ]
            }),
        ),
        (
            "macro_surprise.v1.json",
            serde_json::json!({"schema":"crypto.v3.macro_surprise.v1","rows":[]}),
        ),
    ] {
        std::fs::write(macro_dir.join(name), serde_json::to_vec(&value)?)?;
    }
    Ok(spec)
}

fn seed() -> Fallible<ResidentSeed> {
    Ok(ResidentSeed {
        books: CORE_SYMBOLS
            .into_iter()
            .map(|symbol| Ok((symbol, BarBook::new(Venue::BinanceUm, symbol)?)))
            .collect::<Fallible<_>>()?,
        contexts: CORE_SYMBOLS
            .into_iter()
            .map(|symbol| (symbol, ContextSeries::default()))
            .collect(),
        history_starts: CORE_SYMBOLS
            .into_iter()
            .map(|symbol| (symbol, Ts(SYNTH_START - MINUTE)))
            .collect(),
    })
}

fn policy() -> ResidentPolicy {
    let recorder = RecorderPolicy::initial();
    ResidentPolicy {
        stream: StreamLimits {
            max_bars_per_tf: 1024,
            max_zones: 4096,
            max_revisions: 16384,
            max_live_members: 4096,
        },
        inputs: DecisionInputPolicy {
            barrier: BarrierPolicy::INITIAL,
            max_pending_events: 128,
            max_pending_bytes: 256 * 1024,
            retained_minutes: 16,
            official_mark_window: recorder.mark_official_window,
            mark_close_grace: recorder.rollup_close_grace,
        },
        live: LivePolicy::initial(),
        recorder,
    }
}

#[test]
fn original_owners_and_policy_have_stable_pinned_identity() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let spec = spec(dir.path())?;
    let prepared = PreparedResident::prepare(&spec, seed()?, policy(), None)?;
    let readiness = prepared.read_seed_readiness()?;
    assert_eq!(readiness.len(), CORE_SYMBOLS.len());
    assert!(
        readiness
            .iter()
            .all(|row| row.map_status.starts_with("NOT_READY:")
                && row.last_minute_close_us.is_none()
                && !row.minute_tail_at_seed)
    );
    let pinned = prepared.genesis();
    let same = PreparedResident::prepare(&spec, seed()?, policy(), Some(pinned))?;
    assert_eq!(same.genesis(), pinned);
    assert_eq!(same.config().run_key, prepared.config().run_key);

    let mut changed = seed()?;
    changed
        .books
        .get_mut(&Symbol::BTC)
        .ok_or("BTC owner")?
        .apply_minute(kernel_fixture::minute_bar(
            SYNTH_START - MINUTE,
            100.0,
            101.0,
            99.0,
            100.0,
        )?)?;
    assert!(PreparedResident::prepare(&spec, changed, policy(), Some(pinned)).is_err());
    let mut future = seed()?;
    future
        .books
        .get_mut(&Symbol::BTC)
        .ok_or("BTC owner")?
        .apply_minute(kernel_fixture::minute_bar(
            SYNTH_START,
            100.0,
            101.0,
            99.0,
            100.0,
        )?)?;
    assert!(PreparedResident::prepare(&spec, future, policy(), None).is_err());
    let mut changed = seed()?;
    // Immutable future coverage is allowed, but still changes the original semantic binding.
    changed
        .contexts
        .get_mut(&Symbol::ETH)
        .ok_or("ETH context")?
        .funding_coverage
        .push((Ts(SYNTH_START + MINUTE), Ts(SYNTH_START + 2 * MINUTE)));
    assert!(PreparedResident::prepare(&spec, changed, policy(), Some(pinned)).is_err());
    let mut changed = policy();
    changed.inputs.max_pending_events += 1;
    assert!(PreparedResident::prepare(&spec, seed()?, changed, Some(pinned)).is_err());
    let calendar = spec.lake_root.join("macro/macro_calendar.v1.json");
    let mut value: serde_json::Value = serde_json::from_slice(&std::fs::read(&calendar)?)?;
    value["coverage"]["end_us"] = serde_json::json!(SYNTH_START + 1441 * MINUTE);
    std::fs::write(&calendar, serde_json::to_vec(&value)?)?;
    assert!(PreparedResident::prepare(&spec, seed()?, policy(), Some(pinned)).is_err());
    Ok(())
}

fn snapshot_limits() -> crypto_runtime::kernel::snapshot::KernelSnapshotLimits {
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_runtime::kernel::snapshot::KernelSnapshotLimits;
    use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
    use crypto_shadow::protection::ProtectionSnapshotLimits;
    KernelSnapshotLimits {
        owner: SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
        },
        campaign: CampaignSnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
            protection: ProtectionSnapshotLimits {
                max_pending_minutes: 1000,
                max_line_history: 1000,
                max_filled_versions: 1000,
            },
        },
    }
}

fn artifact_limits() -> crypto_store::checkpoint::CheckpointLimits {
    crypto_store::checkpoint::CheckpointLimits {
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

fn bar_capability_step(
    bar: &crypto_domain::bar::Bar,
    state: crypto_domain::capability::CapabilityState,
) -> Fallible<crypto_runtime::replay::kernel_run::TapeStep> {
    use crypto_domain::capability::Capability;
    use crypto_domain::envelope::Provenance;
    use crypto_runtime::kernel::event::{
        CapabilityFact, EnvelopeFacts, EventPayload, build_envelope,
    };
    let mut step = kernel_fixture::bar_step(bar)?;
    let payload = EventPayload::Capability(CapabilityFact {
        capability: Capability::BookTicker,
        state,
    });
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: None,
            available_at: step.batch.decision_at,
            ingest_seq: Some(1),
            provenance: Provenance::ADirect,
        },
        &payload,
    )?;
    step.payloads.insert(envelope.event_id, payload);
    let mut fields = step.batch.into_fields();
    fields.events.push(envelope);
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    Ok(step)
}

#[test]
fn resident_restores_authenticated_native_artifact_and_original_tape_suffix() -> Fallible<()> {
    resident_artifact_suffix_case(false, false)
}

#[test]
fn resident_restores_companion_artifact_and_original_native_tape_suffix() -> Fallible<()> {
    resident_artifact_suffix_case(true, false)
}

#[test]
fn resident_restores_sealed_only_native_and_companion_with_original_suffix() -> Fallible<()> {
    resident_artifact_suffix_case(false, true)?;
    resident_artifact_suffix_case(true, true)
}

fn resident_artifact_suffix_case(with_companion: bool, sealed_only: bool) -> Fallible<()> {
    use crypto_runtime::decision_tape::{decode_positioned_steps, encode_step};
    use crypto_runtime::recovery::full_state::CheckpointRecovery;
    use crypto_store::lake::ZoneCap;
    use crypto_store::ledger::LockOwner;
    use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};

    let dir = tempfile::tempdir()?;
    let spec = spec(dir.path())?;
    let mut prepared = PreparedResident::prepare(&spec, seed()?, policy(), None)?;
    let genesis = prepared.genesis().clone();
    let companion = (
        "isolated typed companion".to_string(),
        Ts(SYNTH_START + MINUTE),
        vec![0_u64, u64::MAX],
    );
    let ledger_path = dir.path().join("resident.sqlite3");
    let writer = open_ledger_writer(&ledger_path, genesis.run_key())?;
    let ledger = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?;
    let tape_path = dir.path().join("tape");
    let mut tape = TapeWriter::open(
        &tape_path,
        TapeOptions {
            owner: LockOwner::current("resident-bootstrap-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let mut original = prepared.create_fresh_kernel(&ledger)?;
    original.replace_sink(Some(Box::new(WriterSink {
        writer,
        watermark: Watermark::W0,
    })));
    let mut checkpoint_seq = 0;
    for minute in 0..3 {
        let bar =
            kernel_fixture::minute_bar(SYNTH_START + minute * MINUTE, 100.0, 101.0, 99.0, 100.0)?;
        let state = match minute {
            0 => crypto_domain::capability::CapabilityState::Missing,
            1 => crypto_domain::capability::CapabilityState::Recovering,
            _ => crypto_domain::capability::CapabilityState::Ready,
        };
        let step = bar_capability_step(&bar, state)?;
        tape.append(&encode_step(&step)?)?;
        original.step(&step.batch, &step.payloads)?;
        if minute == 0 {
            let rows = TapeReader::open(&tape_path)?
                .records()
                .collect::<Result<Vec<_>, _>>()?;
            let last = rows.last().ok_or("original cut")?.tape_seq;
            let position = decode_positioned_steps(&rows, Some((1, last)), false)?
                .pop()
                .ok_or("decoded cut")?
                .position;
            let captured =
                original.capture_full_state(step.batch.decision_at, snapshot_limits().campaign)?;
            let file = if with_companion {
                captured.write_file_with_companion(
                    dir.path(),
                    "state",
                    1,
                    Some(&position),
                    &companion,
                    artifact_limits(),
                )?
            } else {
                captured.write_file(dir.path(), "state", 1, Some(&position), artifact_limits())?
            };
            original.record_checkpoint(file, step.batch.decision_at)?;
            checkpoint_seq = ledger.verify()?.last_seq;
        }
    }
    let expected_chain = *original.chain();
    let expected_summary = original.state().build_summary();
    // Generate the native continuation reference after detaching its writer.
    original.replace_sink(None);
    let next_bar = kernel_fixture::minute_bar(SYNTH_START + 3 * MINUTE, 100.0, 102.0, 99.0, 101.0)?;
    let next = bar_capability_step(
        &next_bar,
        crypto_domain::capability::CapabilityState::Missing,
    )?;
    original.step(&next.batch, &next.payloads)?;
    let next_chain = *original.chain();
    let next_summary = original.state().build_summary();
    drop(original);
    drop(prepared);
    tape.close()?;

    let sealed_root = spec.lake_root.join("tape");
    let sealed_limits = crypto_store::tape::SealedTapeLimits {
        max_catalog_bytes: 1 << 20,
        max_source_bytes_per_hour: 1 << 20,
        max_parquet_bytes_per_hour: 1 << 20,
        ..crypto_runtime::live::recorder::start::RESIDENT_SEALED_TAPE_LIMITS
    };
    if sealed_only {
        let zone = ZoneCap {
            zone: "Z2".into(),
            cap_bytes: 128 << 20,
        };
        let preflight = crypto_store::retention::Preflight {
            min_free: crypto_store::retention::ByteSize(1),
            write_multiplier: crypto_store::retention::DecimalMilli(1500),
        };
        struct Free;
        impl crypto_store::retention::FreeSpaceProbe for Free {
            fn read_available_bytes(&self, _: &std::path::Path) -> std::io::Result<u64> {
                Ok(1 << 40)
            }
        }
        let mut writer = TapeWriter::open_with_sealed(
            &tape_path,
            &sealed_root,
            TapeOptions {
                owner: LockOwner::current("resident-bootstrap-sealed"),
                policy: TapePolicy::default(),
                zone: zone.clone(),
                sealed_through: 0,
            },
            sealed_limits.clone(),
        )?;
        let original_prefix = writer.prefix()?;
        let hour = crypto_store::tape::SegmentId::hour_of(Ts(SYNTH_START));
        let now = Ts(SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0
            + Dur::HOUR.0
            + crypto_store::tape::TAPE_SEAL_GRACE.0);
        let certificate = writer.seal_closed_hour(
            &sealed_root,
            hour,
            now,
            &sealed_limits,
            &crypto_store::tape::TapeSealBudget {
                zone: &zone,
                preflight: &preflight,
                free_space: &Free,
            },
        )?;
        assert_eq!(certificate.prefix_after, original_prefix);
        writer.close()?;
        let retained = dir.path().join("retained-bootstrap-tape");
        std::fs::create_dir(&retained)?;
        for source in certificate.sources {
            let id = crypto_store::tape::SegmentId {
                seg: source.segment,
                ..hour
            };
            std::fs::rename(id.path(&tape_path)?, retained.join(id.file_name()))?;
        }
    }
    let tape = if sealed_only {
        TapeReader::open_with_sealed(&tape_path, &sealed_root, &sealed_limits)?
    } else {
        TapeReader::open(&tape_path)?
    };
    let rows = tape.records().collect::<Result<Vec<_>, _>>()?;
    let last = rows.last().ok_or("Tape suffix")?.tape_seq;
    let positions = decode_positioned_steps(&rows, Some((1, last)), false)?;
    let before = ledger.verify()?;
    let mut reopened = PreparedResident::prepare(&spec, seed()?, policy(), Some(&genesis))?;
    let mut input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: dir.path(),
        checkpoint_seq,
        tape: &tape,
        tape_range: Some((1, last)),
        artifact_limits: artifact_limits(),
        kernel_limits: snapshot_limits(),
    };
    input.read_control = crypto_store::checkpoint::CheckpointReadControl::new(|| {
        Err(std::io::Error::other("fixture operator stop before native recovery"))
    });
    let mut cancelled = PreparedResident::prepare(&spec, seed()?, policy(), Some(&genesis))?;
    let error = if with_companion {
        cancelled.recover_kernel_with_companion::<(String, Ts, Vec<u64>)>(&input)
            .err().ok_or("stopped companion recovery returned state")?.to_string()
    } else {
        cancelled.recover_kernel(&input)
            .err().ok_or("stopped native recovery returned state")?.to_string()
    };
    assert!(error.contains("fixture operator stop before native recovery"), "{error}");
    assert_eq!(ledger.verify()?, before, "interrupted recovery cannot change the original ledger");
    input.read_control = Default::default();
    let mut recovered = if with_companion {
        let (kernel, returned) =
            reopened.recover_kernel_with_companion::<(String, Ts, Vec<u64>)>(&input)?;
        assert_eq!(
            returned, companion,
            "companion remains exact checkpoint state"
        );
        kernel
    } else {
        reopened.recover_kernel(&input)?
    };
    assert_eq!(recovered.completed_steps, 3);
    assert_eq!(
        recovered.last_cut.as_ref(),
        positions.last().map(|cut| &cut.position)
    );
    assert_eq!(*recovered.kernel.chain(), expected_chain);
    assert_eq!(recovered.kernel.state().build_summary(), expected_summary);
    assert_eq!(ledger.verify()?, before);
    recovered.kernel.step(&next.batch, &next.payloads)?;
    assert_eq!(*recovered.kernel.chain(), next_chain);
    assert_eq!(recovered.kernel.state().build_summary(), next_summary);
    assert_eq!(
        ledger.verify()?,
        before,
        "resident recovery leaves the writer detached"
    );
    Ok(())
}

#[test]
fn descriptor_is_bounded_nonreplacing_and_rejects_tamper() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("genesis.json");
    let prepared = PreparedResident::prepare(&spec(dir.path())?, seed()?, policy(), None)?;
    let genesis = prepared.genesis();
    assert!(genesis.publish(&path, 1).is_err());
    assert!(!path.exists());
    assert!(genesis.publish(&path, 1 << 20)?);
    let original = std::fs::read(&path)?;
    assert_eq!(ResidentGenesis::read(&path, original.len())?, *genesis);
    assert!(ResidentGenesis::read(&path, original.len() - 1).is_err());
    assert!(!genesis.publish(&path, 1 << 20)?);
    assert_eq!(std::fs::read(&path)?, original);
    let mut value: serde_json::Value = serde_json::from_slice(&original)?;
    value["identity"]["seed_at"] = serde_json::json!(SYNTH_START + MINUTE);
    let tampered = serde_json::to_vec(&value)?;
    std::fs::write(&path, &tampered)?;
    assert!(ResidentGenesis::read(&path, 1 << 20).is_err());
    assert!(genesis.publish(&path, 1 << 20).is_err());
    assert_eq!(std::fs::read(&path)?, tampered);
    Ok(())
}

#[test]
fn fresh_native_kernel_requires_matching_empty_sql_genesis() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let spec = spec(dir.path())?;
    let mut prepared = PreparedResident::prepare(&spec, seed()?, policy(), None)?;
    let key = prepared.config().run_key;
    let wrong_path = dir.path().join("wrong.sqlite3");
    let other_key = kernel_fixture::synthetic_config()?.run_key;
    assert_ne!(key, other_key);
    drop(open_ledger_writer(&wrong_path, other_key)?);
    let wrong = LedgerReader::open(&wrong_path, &LedgerPolicy::default())?;
    assert!(prepared.create_fresh_kernel(&wrong).is_err());

    let path = dir.path().join("resident.sqlite3");
    let writer = open_ledger_writer(&path, key)?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    {
        let mut kernel = prepared.create_fresh_kernel(&reader)?;
        assert_eq!(kernel.state().authority.mode, KillMode::Entries);
        assert_eq!(kernel.chain().count(), 0);
        kernel.replace_sink(Some(Box::new(WriterSink {
            writer,
            watermark: Watermark::W0,
        })));
        let bar = kernel_fixture::minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.0)?;
        let step = bar_capability_step(&bar, crypto_domain::capability::CapabilityState::Missing)?;
        kernel.step(&step.batch, &step.payloads)?;
        assert!(kernel.chain().count() > 0);
    }
    assert!(reader.verify()?.last_seq > 0);
    assert!(prepared.create_fresh_kernel(&reader).is_err());
    let mut reopened =
        PreparedResident::prepare(&spec, seed()?, policy(), Some(prepared.genesis()))?;
    assert!(reopened.create_fresh_kernel(&reader).is_err());
    Ok(())
}

#[test]
fn original_input_pointer_and_cold_assembly_survive_unavailable_sources() -> Fallible<()> {
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_runtime::live::recorder::resident::{OriginalAuxiliaryInputs, ResidentOrigin};
    use crypto_store::checkpoint::CheckpointLimits;
    let dir = tempfile::tempdir()?;
    let mut original_spec = spec(dir.path())?;
    let mut original_seed = seed()?;
    let auxiliary = OriginalAuxiliaryInputs::load(&original_spec)?;
    let limits = CheckpointLimits {
        max_file_bytes: 256 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 2_000_000,
        max_text_bytes: 128 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    };
    let owner_limits = SnapshotLimits {
        max_entries: 2_000_000,
        max_string_bytes: 128 << 20,
    };
    let artifact_root = dir.path().join("original");
    let seed_file =
        original_seed.publish_artifact(&original_spec, &artifact_root, "owners", limits)?;
    let auxiliary_file =
        auxiliary.publish_artifact(&original_spec, &artifact_root, "owners", limits)?;
    let prepared = PreparedResident::prepare_with_original(
        &original_spec,
        original_seed,
        policy(),
        None,
        Some(auxiliary),
    )?;
    let pinned = prepared.genesis().clone();
    let origin = ResidentOrigin::create(pinned.clone(), seed_file, auxiliary_file)?;
    drop(prepared);
    let path = dir.path().join("origin.json");
    assert!(origin.publish(&path, 1).is_err());
    assert!(!path.exists());
    assert!(origin.publish(&path, 1 << 20)?);
    let original_bytes = std::fs::read(&path)?;
    assert_eq!(ResidentOrigin::read(&path, original_bytes.len())?, origin);
    assert!(ResidentOrigin::read(&path, original_bytes.len() - 1).is_err());
    assert!(!origin.publish(&path, 1 << 20)?);
    let mut changed = origin.auxiliary().clone();
    changed.bytes += 1;
    let conflict = ResidentOrigin::create(pinned.clone(), origin.seed().clone(), changed)?;
    assert!(conflict.publish(&path, 1 << 20).is_err());
    assert_eq!(std::fs::read(&path)?, original_bytes);
    assert!(
        !std::fs::read_dir(dir.path())?.any(|entry| entry.is_ok_and(|entry| entry
            .file_name()
            .to_string_lossy()
            .starts_with(".resident-origin-")))
    );

    // Every mutable source location is unavailable. Restore uses authenticated owner bodies,
    // original catalog membership and the same native assembler, without source discovery.
    original_spec.lake_root = dir.path().join("unavailable/lake");
    original_spec.mmr_table = dir.path().join("unavailable/mmr.toml");
    original_spec.registry_manifest = dir.path().join("unavailable/registry.toml");
    original_spec.strategies_root = dir.path().join("unavailable/strategies");
    assert!(OriginalAuxiliaryInputs::load(&original_spec).is_err());
    let restored_seed = ResidentSeed::read_artifact(
        &original_spec,
        &artifact_root,
        origin.seed(),
        &pinned,
        limits,
        owner_limits,
    )?;
    let restored_auxiliary = OriginalAuxiliaryInputs::read_artifact(
        &original_spec,
        &artifact_root,
        origin.auxiliary(),
        &pinned,
        limits,
        owner_limits,
    )?;
    let restored = PreparedResident::prepare_with_original(
        &original_spec,
        restored_seed,
        policy(),
        Some(&pinned),
        Some(restored_auxiliary),
    )?;
    assert_eq!(restored.genesis(), &pinned);
    assert_eq!(restored.config().run_key, pinned.run_key());
    let escaped = crypto_store::ledger::CheckpointFile {
        path: "../escaped.cpipc".into(),
        ..origin.seed().clone()
    };
    assert!(ResidentOrigin::create(pinned, escaped, origin.auxiliary().clone()).is_err());
    Ok(())
}

// Encoding/owner recovery evidence only; these synthetic bars do not certify resident operation.
mod original_seed_artifact {
    use super::*;
    use crypto_domain::num::{Dur, Px, Rate, Vol};
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_domain::time::Tf;
    use crypto_map::liquidation::{LiqInputs, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint};
    use crypto_runtime::dump::book::BarBookSnapshot;
    use crypto_runtime::live::recorder::resident::ResidentSourceIdentity;
    use crypto_runtime::replay::context::{FundingPoint, LiqSeries, PositioningPoint};
    use crypto_scenario::micro::{AggIdRange, TapeMinute, TradeMinuteStats, TradeRollup1m};
    use crypto_store::checkpoint::{
        CheckpointEncodingObservation, CheckpointLimits, write_checkpoint_observed,
    };
    use serde::Serialize;
    use std::collections::BTreeMap;

    fn limits() -> CheckpointLimits {
        CheckpointLimits {
            max_file_bytes: 768 << 20,
            max_tokens: 128_000_000,
            max_text_bytes: 32 << 20,
            ..artifact_limits()
        }
    }
    fn owners() -> SnapshotLimits {
        SnapshotLimits {
            max_entries: 20_000_000,
            max_string_bytes: 32 << 20,
        }
    }
    fn context() -> ContextSeries {
        let at = Ts(SYNTH_START - 3 * MINUTE);
        let wide = Vol((1i128 << 100) + 17);
        ContextSeries {
            trades: vec![
                TradeRollup1m {
                    open_time: at,
                    available_at: Ts(at.0 + MINUTE),
                    tape: TapeMinute::Complete(TradeMinuteStats {
                        taker_buy: wide,
                        taker_sell: Vol(9),
                        agg_ids: Some(AggIdRange {
                            first: u64::MAX - 1,
                            last: u64::MAX,
                        }),
                    }),
                },
                TradeRollup1m {
                    open_time: Ts(at.0 + MINUTE),
                    available_at: Ts(at.0 + 2 * MINUTE),
                    tape: TapeMinute::Gapped,
                },
                TradeRollup1m {
                    open_time: Ts(at.0 + 2 * MINUTE),
                    available_at: Ts(SYNTH_START),
                    tape: TapeMinute::Complete(TradeMinuteStats {
                        taker_buy: Vol(0),
                        taker_sell: Vol(0),
                        agg_ids: None,
                    }),
                },
            ],
            trade_coverage: vec![(at, Ts(SYNTH_START))],
            funding: vec![FundingPoint {
                funding_time: at,
                admitted_at: at,
                interval: Dur::HOUR,
                rate: Rate(-17),
            }],
            funding_coverage: vec![(at, Ts(SYNTH_START))],
            positioning: vec![PositioningPoint {
                snapshot_at: at,
                admitted_at: at,
                crowd: Rate(100_000_017),
                top: Rate(99_999_997),
            }],
            positioning_coverage: vec![(at, Ts(SYNTH_START))],
            liquidation: Some(LiqSeries {
                data_start: at,
                inputs: LiqInputs {
                    minutes: vec![LiqMinute {
                        open_time: at,
                        admitted_at: Ts(at.0 + MINUTE),
                        high: Px(10_100_000_000),
                        low: Px(9_900_000_000),
                        volume: wide,
                        quote_volume: wide,
                        taker_buy_quote: Vol(7),
                    }],
                    oi: vec![LiqOiPoint {
                        at,
                        admitted_at: at,
                        open_interest: wide,
                    }],
                    top: vec![LiqTopPoint {
                        at,
                        admitted_at: at,
                        ratio: Rate(100_000_001),
                    }],
                    hyperliquid: vec![LiqVenuePoint {
                        sample_time: at,
                        admitted_at: at,
                        open_interest: wide,
                        max_leverage: 20,
                    }],
                },
            }),
        }
    }
    fn native_seed(full: bool) -> Fallible<ResidentSeed> {
        let mut out = seed()?;
        for symbol in CORE_SYMBOLS {
            let minutes = if full {
                // Same original full-day count plus the actually unadmitted final M1 tail:
                // four 1,130-D1 owners and the 190-D1 BNB owner, not shortened warmup.
                (if symbol == Symbol::BNB { 191 } else { 1131 }) * 1440
            } else {
                3
            };
            let start = SYNTH_START - minutes * MINUTE;
            out.history_starts.insert(symbol, Ts(start));
            let book = out.books.get_mut(&symbol).ok_or("native seed book")?;
            // An original unread prefix is not replaced by fabricated bars or coverage.
            book.record_unread(crypto_runtime::dump::UnreadSpan {
                t0_us: start - MINUTE,
                t1_us: start,
                kind: crypto_runtime::dump::UnreadKind::BeforeCoverage,
                reason: "original isolated source prefix".into(),
            })?;
            let admitted_minutes = minutes - i64::from(full);
            for minute in 0..admitted_minutes {
                let price = 100.0 + (minute % 1440) as f64 / 100.0;
                let mut fields = kernel_fixture::minute_bar(
                    start + minute * MINUTE,
                    price,
                    price + 1.0,
                    price - 1.0,
                    price,
                )?
                .into_fields();
                fields.series_id.symbol = symbol;
                if minute + 1 == admitted_minutes {
                    fields.volume = Vol((1i128 << 100) + 17);
                }
                book.apply_minute(crypto_domain::bar::Bar::try_from(fields)?)?;
                // Same original month-at-a-time loading/materialization as load_history_book.
                let close = Ts(start + (minute + 1) * MINUTE);
                if Tf::MO1.is_bar_open(close)? || minute + 1 == admitted_minutes {
                    book.materialize_through(close)?;
                }
            }
            book.materialize_through(Ts(SYNTH_START))?;
            out.contexts.insert(symbol, context());
        }
        Ok(out)
    }

    // The original v1 writer's named book and positional context body, without a Value tree.
    #[derive(Serialize)]
    struct Legacy<'a, B: Serialize> {
        schema: &'static str,
        seed_at: Ts,
        venue: Venue,
        bindings: &'a [ResidentSourceIdentity],
        sources: Vec<LegacySource<'a, B>>,
    }
    #[derive(Serialize)]
    struct LegacySource<'a, B: Serialize> {
        symbol: Symbol,
        history_start: Ts,
        book: B,
        context: &'a LegacyContext,
    }
    type OriginalTradeRow = (Ts, Ts, Option<(i128, i128, Option<(u64, u64)>)>);
    #[derive(Serialize)]
    struct LegacyContext {
        trades: Vec<OriginalTradeRow>,
        trade_coverage: Vec<(Ts, Ts)>,
        funding: Vec<(Ts, Ts, Dur, Rate)>,
        funding_coverage: Vec<(Ts, Ts)>,
        positioning: Vec<(Ts, Ts, Rate, Rate)>,
        positioning_coverage: Vec<(Ts, Ts)>,
        liquidation: Option<LegacyLiquidation>,
    }
    #[derive(Serialize)]
    struct LegacyLiquidation {
        data_start: Ts,
        minutes: Vec<(Ts, Ts, Px, Px, i128, i128, i128)>,
        oi: Vec<(Ts, Ts, i128)>,
        top: Vec<(Ts, Ts, Rate)>,
        hyperliquid: Vec<(Ts, Ts, i128, u32)>,
    }
    fn legacy_context(c: &ContextSeries) -> LegacyContext {
        LegacyContext {
            trades: c
                .trades
                .iter()
                .map(|r| {
                    (
                        r.open_time,
                        r.available_at,
                        match r.tape {
                            TapeMinute::Gapped => None,
                            TapeMinute::Complete(s) => Some((
                                s.taker_buy.0,
                                s.taker_sell.0,
                                s.agg_ids.map(|ids| (ids.first, ids.last)),
                            )),
                        },
                    )
                })
                .collect(),
            trade_coverage: c.trade_coverage.clone(),
            funding: c
                .funding
                .iter()
                .map(|r| (r.funding_time, r.admitted_at, r.interval, r.rate))
                .collect(),
            funding_coverage: c.funding_coverage.clone(),
            positioning: c
                .positioning
                .iter()
                .map(|r| (r.snapshot_at, r.admitted_at, r.crowd, r.top))
                .collect(),
            positioning_coverage: c.positioning_coverage.clone(),
            liquidation: c.liquidation.as_ref().map(|l| LegacyLiquidation {
                data_start: l.data_start,
                minutes: l
                    .inputs
                    .minutes
                    .iter()
                    .map(|r| {
                        (
                            r.open_time,
                            r.admitted_at,
                            r.high,
                            r.low,
                            r.volume.0,
                            r.quote_volume.0,
                            r.taker_buy_quote.0,
                        )
                    })
                    .collect(),
                oi: l
                    .inputs
                    .oi
                    .iter()
                    .map(|r| (r.at, r.admitted_at, r.open_interest.0))
                    .collect(),
                top: l
                    .inputs
                    .top
                    .iter()
                    .map(|r| (r.at, r.admitted_at, r.ratio))
                    .collect(),
                hyperliquid: l
                    .inputs
                    .hyperliquid
                    .iter()
                    .map(|r| {
                        (
                            r.sample_time,
                            r.admitted_at,
                            r.open_interest.0,
                            r.max_leverage,
                        )
                    })
                    .collect(),
            }),
        }
    }
    fn exact_restore_case(full: bool) -> Fallible<()> {
        let dir = tempfile::tempdir()?;
        let mut original_spec = spec(dir.path())?;
        let mut original = native_seed(full)?;
        let mut compact = CheckpointEncodingObservation::default();
        let pointer = original.publish_artifact_observed(
            &original_spec,
            dir.path(),
            "owners",
            limits(),
            &mut compact,
        )?;
        assert!(compact.serialization_completed && compact.artifact_published);
        assert!(compact.accepted.variable_bytes <= limits().max_text_bytes);
        assert!(compact.accepted.integer128_bytes > 0);
        let snapshots: BTreeMap<_, BarBookSnapshot> = original
            .books
            .iter()
            .map(|(&s, b)| Ok((s, b.capture_snapshot_checked(Ts(SYNTH_START))?)))
            .collect::<Fallible<_>>()?;
        let contexts = original.contexts.clone();
        let prepared = PreparedResident::prepare(&original_spec, original, policy(), None)?;
        let pinned = prepared.genesis().clone();
        drop(prepared);
        let legacy_contexts: BTreeMap<_, _> = contexts
            .iter()
            .map(|(&s, c)| (s, legacy_context(c)))
            .collect();
        let named = Legacy {
            schema: "crypto.v3.ResidentOriginalSeed.v1",
            seed_at: Ts(SYNTH_START),
            venue: Venue::BinanceUm,
            bindings: pinned.sources(),
            sources: pinned
                .sources()
                .iter()
                .map(|s| LegacySource {
                    symbol: s.symbol,
                    history_start: s.history_start,
                    book: &snapshots[&s.symbol],
                    context: &legacy_contexts[&s.symbol],
                })
                .collect(),
        };
        let mut legacy = CheckpointEncodingObservation::default();
        let old = write_checkpoint_observed(dir.path(), "legacy", &named, limits(), &mut legacy);
        if full {
            assert!(
                old.as_ref()
                    .is_err_and(|e| e.to_string().contains("text bytes"))
            );
            assert!(!legacy.artifact_published && !legacy.serialization_completed);
            assert!(legacy.accepted.field_key_bytes > compact.accepted.field_key_bytes);
            assert!(snapshots.iter().all(|(&s, b)| {
                b.series
                    .iter()
                    .find(|r| r.tf == Tf::D1)
                    .is_some_and(|r| r.bars.len() == if s == Symbol::BNB { 190 } else { 1130 })
            }));
        }
        eprintln!(
            "original_seed_encoding: full={full}, bytes={}, compact={}, named_prefix={}",
            pointer.bytes,
            serde_json::to_string(&compact.accepted)?,
            serde_json::to_string(&legacy.accepted)?
        );
        // Every mutable source is unavailable; normalized original owners carry cold authority.
        original_spec.lake_root = dir.path().join("unavailable/lake");
        original_spec.registry_manifest = dir.path().join("unavailable/registry");
        original_spec.mmr_table = dir.path().join("unavailable/mmr");
        original_spec.strategies_root = dir.path().join("unavailable/packages");
        for file in std::iter::once(&pointer).chain(old.as_ref().ok()) {
            let restored = ResidentSeed::read_artifact(
                &original_spec,
                dir.path(),
                file,
                &pinned,
                limits(),
                owners(),
            )?;
            for symbol in CORE_SYMBOLS {
                assert_eq!(
                    restored.books[&symbol].capture_snapshot_checked(Ts(SYNTH_START))?,
                    snapshots[&symbol]
                );
                assert_eq!(
                    restored.contexts[&symbol].capture_snapshot_identity()?,
                    contexts[&symbol].capture_snapshot_identity()?
                );
            }
            assert!(
                ResidentSeed::read_artifact(
                    &original_spec,
                    dir.path(),
                    file,
                    &pinned,
                    limits(),
                    SnapshotLimits {
                        max_entries: 1,
                        ..owners()
                    }
                )
                .is_err()
            );
        }
        if !full {
            let wrong_tag = Legacy {
                schema: named.schema,
                seed_at: named.seed_at,
                venue: named.venue,
                bindings: named.bindings,
                sources: pinned
                    .sources()
                    .iter()
                    .map(|s| LegacySource {
                        symbol: s.symbol,
                        history_start: s.history_start,
                        book: (2u32, &snapshots[&s.symbol]),
                        context: &legacy_contexts[&s.symbol],
                    })
                    .collect(),
            };
            let bad = write_checkpoint_observed(
                dir.path(),
                "unsupported",
                &wrong_tag,
                limits(),
                &mut CheckpointEncodingObservation::default(),
            )?;
            assert!(
                ResidentSeed::read_artifact(
                    &original_spec,
                    dir.path(),
                    &bad,
                    &pinned,
                    limits(),
                    owners()
                )
                .is_err()
            );
            // Each nested list fits individually, but they exceed the caller's aggregate
            // allocation budget. Reject during decoding, before native-owner validation.
            let mut expanded = snapshots.clone();
            for book in expanded.values_mut() {
                book.aggregator.derived_tfs = vec![Tf::H1; 100];
            }
            let nested = Legacy {
                schema: named.schema,
                seed_at: named.seed_at,
                venue: named.venue,
                bindings: named.bindings,
                sources: pinned
                    .sources()
                    .iter()
                    .map(|s| LegacySource {
                        symbol: s.symbol,
                        history_start: s.history_start,
                        book: &expanded[&s.symbol],
                        context: &legacy_contexts[&s.symbol],
                    })
                    .collect(),
            };
            let file = write_checkpoint_observed(
                dir.path(),
                "nested-budget",
                &nested,
                limits(),
                &mut CheckpointEncodingObservation::default(),
            )?;
            let error = ResidentSeed::read_artifact(
                &original_spec,
                dir.path(),
                &file,
                &pinned,
                limits(),
                SnapshotLimits {
                    max_entries: 300,
                    ..owners()
                },
            )
            .err()
            .ok_or("nested owner allocation exceeded its aggregate budget")?;
            assert!(
                error
                    .to_string()
                    .contains("native history decode entry bound")
            );
        }
        Ok(())
    }
    #[test]
    fn named_v1_and_tagged_original_seed_restore_exact_numeric_and_source_owners() -> Fallible<()> {
        exact_restore_case(false)
    }
    #[test]
    #[ignore = "full CORE5 36-month original owner encoding; run explicitly with production caps"]
    fn full_core5_original_seed_fits_production_codec_without_history_loss() -> Fallible<()> {
        exact_restore_case(true)
    }
}

// One small genuine Store checkpoint, not a fabricated snapshot or a runnable cold resident.
mod checked_cold_fixture {
    use super::*;
    use crypto_domain::canonical::encode_canonical;
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_runtime::live::endpoint::{PublicRestRequest, RestEndpoint};
    use crypto_runtime::live::ingest::IngestInput;
    use crypto_runtime::live::normalize::rest::decode_rest_body;
    use crypto_runtime::live::recorder::checkpoint::RecorderCheckpointLimits;
    use crypto_runtime::live::recorder::core::RecorderCore;
    use crypto_runtime::live::recorder::resident::cold_recovery::{
        ColdResidentReadRequest, PreparedColdResident,
    };
    use crypto_runtime::live::recorder::resident::config::ResidentConfig;
    use crypto_runtime::live::recorder::resident::{OriginalAuxiliaryInputs, ResidentOrigin};
    use crypto_runtime::live::recorder::session::DecisionSession;
    use crypto_runtime::live::recorder::sink::{StoreRollupSink, StoreSinkConfig};
    use crypto_store::control_inbox::InboxReadLimits;
    use crypto_store::lake::ZoneCap;
    use crypto_store::ledger::LockOwner;
    use crypto_store::retention::{
        ArchiveBounds, ArchiveRequest, ByteSize, COLD_REPLICA_FILE, COLD_REPLICA_FORMAT,
        CheckedColdReplica, ColdReplicaBudget, ColdReplicaFile, ColdReplicaReceipt,
        ColdReplicaRoot, DecimalMilli, FreeSpaceProbe, Preflight, RetentionClass, SourceRole,
        compute_file_sha256,
    };
    use crypto_store::tape::sealed::{SealedTapeLimits, TapeArchiveOwner};
    use crypto_store::tape::{
        SegmentEnd, SegmentId, TAPE_SEAL_GRACE, TapeOptions, TapePolicy, TapeReader,
        TapeSealBudget, TapeWriter,
    };
    use std::path::Path;
    use std::sync::Arc;

    struct Free;
    impl FreeSpaceProbe for Free {
        fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
            Ok(500 << 30)
        }
    }

    fn rest_bar(symbol: Symbol, minute: i64, at: Ts) -> Fallible<IngestInput> {
        let open = SYNTH_START + minute * MINUTE;
        let request = PublicRestRequest::klines_1m(symbol, 2)?;
        let body = serde_json::json!([[
            open / 1000,
            "100",
            "110",
            "90",
            "101",
            "1",
            (open + MINUTE) / 1000 - 1,
            "100",
            1,
            "0.5",
            "50",
            "0"
        ]]);
        Ok(IngestInput::RestPolled {
            endpoint: RestEndpoint::Klines1m,
            symbol,
            frames: decode_rest_body(&request, body.to_string().as_bytes(), at)?,
            trade_poll: None,
            at,
        })
    }

    pub(super) fn fixture_config(source: &KernelRunSpec) -> ResidentConfig {
        ResidentConfig {
            schema: "crypto.v3.resident.v1".into(),
            name: source.name.clone(),
            seed_at_us: SYNTH_START,
            history_starts_us: CORE_SYMBOLS
                .into_iter()
                .map(|s| (s, SYNTH_START - MINUTE))
                .collect(),
            stfs: source.stfs.clone(),
            trend_bars: source.trend_bars,
            tick_e8: source.tick.0,
            lake_root: "lake".into(),
            holdout_ledger: "holdout.jsonl".into(),
            mmr_table: "unavailable/mmr.toml".into(),
            strategies_root: "unavailable/strategies".into(),
            registry_manifest: "unavailable/registry.toml".into(),
            storage_policy: "unavailable/storage.toml".into(),
            architecture: "unavailable/architecture.md".into(),
            ledger_path: "ledger.sqlite3".into(),
            genesis_path: "genesis.json".into(),
            origin_path: "origin.json".into(),
            checkpoint_root: ".".into(),
            checkpoint_directory: "state".into(),
            readmodel_root: "readmodel".into(),
            control_inbox: "inbox.sqlite3".into(),
            stream: policy().stream,
            max_pending_events: policy().inputs.max_pending_events,
            max_pending_bytes: policy().inputs.max_pending_bytes,
            retained_minutes: policy().inputs.retained_minutes,
            checkpoint_every_us: MINUTE,
            max_checkpoint_file_bytes: 256 << 20,
            max_checkpoint_tokens: 2_000_000,
            max_snapshot_entries: 2_000_000,
            margin_source_limit: crypto_runtime::kernel::INITIAL_MARGIN_SOURCE_LIMIT,
            max_snapshot_text_bytes: 128 << 20,
        }
    }

    fn copy_tree(
        original: &Path,
        directory: &Path,
        cold: &Path,
        receipt: &mut ColdReplicaReceipt,
        omitted: &[String],
    ) -> Fallible<()> {
        for entry in std::fs::read_dir(directory)? {
            let entry = entry?;
            let path = entry.path();
            if entry.file_type()?.is_dir() {
                copy_tree(original, &path, cold, receipt, omitted)?;
            } else {
                assert!(
                    entry.file_type()?.is_file(),
                    "fixture has no symlink sources"
                );
                let relative = path.strip_prefix(original)?;
                if omitted.iter().any(|value| Path::new(value) == relative) {
                    continue;
                }
                let target = cold.join("kernel").join(relative);
                std::fs::create_dir_all(target.parent().ok_or("replica parent")?)?;
                let copied_bytes = std::fs::copy(&path, &target)?;
                let (sha256, bytes) = compute_file_sha256(&target)?;
                assert_eq!(
                    bytes, copied_bytes,
                    "the copied file has the exact copied length"
                );
                receipt.files.push(ColdReplicaFile {
                    root: 0,
                    path: relative
                        .to_str()
                        .ok_or("UTF-8 fixture path")?
                        .replace('\\', "/"),
                    bytes,
                    sha256,
                });
            }
        }
        Ok(())
    }

    fn checked(
        cold: &Path,
        origin: &Path,
        receipt: &ColdReplicaReceipt,
        config: &ResidentConfig,
        zone: &ZoneCap,
        preflight: &Preflight,
    ) -> Fallible<Arc<CheckedColdReplica>> {
        let bytes = encode_canonical(&serde_json::to_value(receipt)?)?;
        let receipt_path = cold.join(COLD_REPLICA_FILE);
        std::fs::write(&receipt_path, &bytes)?;
        let (receipt_sha256, receipt_bytes) = compute_file_sha256(&receipt_path)?;
        assert_eq!(receipt_bytes, bytes.len() as u64);
        Ok(Arc::new(CheckedColdReplica::read(
            cold,
            &[origin.to_path_buf()],
            &receipt_sha256,
            &ColdReplicaBudget {
                max_receipt_bytes: config.max_snapshot_text_bytes as u64,
                max_files: config.max_snapshot_entries,
                max_file_bytes: config.max_checkpoint_file_bytes,
                max_text_bytes: config.max_snapshot_text_bytes,
                zone,
                preflight,
                free_space: &Free,
            },
        )?))
    }

    #[test]
    fn checked_cold_native_recorder_restores_absent_origin_and_refuses_missing_originals_and_budgets()
    -> Fallible<()> {
        verify_checked_cold_native_recorder(false)
    }

    #[test]
    fn checked_cold_native_recorder_restores_packed_owners_and_token_basis() -> Fallible<()> {
        verify_checked_cold_native_recorder(true)
    }

    fn verify_checked_cold_native_recorder(packed: bool) -> Fallible<()> {
        let dir = tempfile::tempdir()?;
        let origin = dir.path().join("origin");
        std::fs::create_dir_all(&origin)?;
        let origin = origin.canonicalize()?;
        let source = spec(&origin)?;
        // Current sources are read once to publish original native owners. They are not copied
        // or revisited by cold preparation; only these authenticated owner artifacts are used.
        let auxiliary = OriginalAuxiliaryInputs::load(&source)?;
        let raw_config = fixture_config(&source);
        let config_path = origin.join("resident.toml");
        std::fs::write(&config_path, toml::to_string(&raw_config)?)?;
        let config = ResidentConfig::read(&config_path, &origin)?;
        let mut small_entries = raw_config.clone();
        small_entries.max_snapshot_entries = 1;
        small_entries.margin_source_limit = 1;
        std::fs::write(
            origin.join("entry-limit.toml"),
            toml::to_string(&small_entries)?,
        )?;
        let mut small_text = raw_config.clone();
        small_text.max_snapshot_text_bytes = 1;
        std::fs::write(
            origin.join("text-limit.toml"),
            toml::to_string(&small_text)?,
        )?;
        let holdout = serde_json::json!({"schema":crypto_store::holdout::LEDGER_SCHEMA,
            "seq":1,"kind":"BURNED","id":"COLD-FIXTURE","unit":null,"identity":null,
            "prev_sha256":"0".repeat(64),"created_at_us":SYNTH_START,"reason":"isolated synthetic inputs",
            "source":"resident-bootstrap fixture","symbols":["BTC","ETH","SOL","XRP","BNB"],
            "venue":"binance_um","window":{"t0_us":SYNTH_START-MINUTE,
                "t1_us":SYNTH_START+3*MINUTE,"end_open":false}});
        let mut holdout_bytes = encode_canonical(&holdout)?;
        holdout_bytes.push(b'\n');
        std::fs::write(&config.holdout_ledger, holdout_bytes)?;
        let spec = config.spec();
        assert!(PreparedResident::read_original(&config, &Default::default()).is_err());
        let mut original_seed = seed()?;
        let seed_file =
            original_seed.publish_artifact(&spec, &origin, "owners", artifact_limits())?;
        let aux_file = auxiliary.publish_artifact(&spec, &origin, "owners", artifact_limits())?;
        let mut prepared = PreparedResident::prepare_with_original(
            &spec,
            original_seed,
            config.policy(),
            None,
            Some(auxiliary),
        )?;
        let genesis = prepared.genesis().clone();
        genesis.publish(&config.genesis_path, 1 << 20)?;
        ResidentOrigin::create(genesis.clone(), seed_file.clone(), aux_file.clone())?
            .publish(&config.origin_path, 1 << 20)?;
        if !packed {
            let restored = PreparedResident::read_original(&config, &Default::default())?;
            assert_eq!(restored.genesis(), &genesis);
            drop(restored);
            // A diagnostic never treats a missing original as permission for fresh genesis.
            for missing in [
                config.genesis_path.clone(),
                config.origin_path.clone(),
                config.checkpoint_root.join(&aux_file.path),
                config.checkpoint_root.join(&seed_file.path),
            ] {
                let held = missing.with_extension("fixture-held");
                std::fs::rename(&missing, &held)?;
                let refused = PreparedResident::read_original(&config, &Default::default());
                std::fs::rename(&held, &missing)?;
                assert!(refused.is_err(), "missing {}", missing.display());
            }
            let stopped = crypto_store::checkpoint::CheckpointReadControl::new(|| {
                Err(std::io::Error::other("fixture read-only bootstrap stop"))
            });
            assert!(PreparedResident::read_original(&config, &stopped).is_err());
        }
        let writer = open_ledger_writer(&config.ledger_path, genesis.run_key())?;
        let ledger = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default())?;
        let mut kernel = prepared.create_fresh_kernel(&ledger)?;
        kernel.replace_sink(Some(Box::new(WriterSink {
            writer,
            watermark: Watermark::W0,
        })));
        let mut core = RecorderCore::new(
            config.policy().live,
            config.policy().recorder,
            Ts(SYNTH_START),
        );
        let zone = ZoneCap {
            zone: "Z2".into(),
            cap_bytes: 256 << 20,
        };
        let preflight = Preflight {
            min_free: ByteSize(10 << 30),
            write_multiplier: DecimalMilli(1500),
        };
        let tape_options = || TapeOptions {
            owner: LockOwner::current("cold-native-fixture"),
            policy: TapePolicy::default(),
            zone: zone.clone(),
            sealed_through: 0,
        };
        let active = origin.join("tape");
        let sealed = config.lake_root.join("tape");
        let mut sink = StoreRollupSink::open(
            StoreSinkConfig {
                lake_root: config.lake_root.clone(),
                tape_root: active.clone(),
                producer: "cold-native-fixture".into(),
                capture_id: "cold-native-fixture".into(),
                preflight: preflight.clone(),
                staging_zone: ZoneCap {
                    zone: "Z7".into(),
                    cap_bytes: 128 << 20,
                },
                tape: tape_options(),
                window: Dur::HOUR,
            },
            &config.policy().recorder,
            Box::new(Free),
        )?;
        let owner = SnapshotLimits {
            max_entries: config.max_snapshot_entries,
            max_string_bytes: config.max_snapshot_text_bytes,
        };
        let mut artifact = artifact_limits();
        artifact.max_file_bytes = config.max_checkpoint_file_bytes;
        artifact.max_tokens = config.max_checkpoint_tokens;
        artifact.max_text_bytes = config.max_snapshot_text_bytes as u64;
        let mut kernel_limits = snapshot_limits();
        kernel_limits.owner = owner;
        kernel_limits.campaign.max_entries = owner.max_entries;
        kernel_limits.campaign.max_string_bytes = owner.max_string_bytes;
        kernel_limits.campaign.protection.max_pending_minutes = owner.max_entries;
        kernel_limits.campaign.protection.max_line_history = owner.max_entries;
        kernel_limits.campaign.protection.max_filled_versions = owner.max_entries;
        let limits = RecorderCheckpointLimits {
            artifact,
            kernel: kernel_limits,
            live: owner,
        };
        let checkpoint_seq;
        let basis_file;
        {
            let mut session =
                DecisionSession::new(&mut kernel, Ts(SYNTH_START), config.policy().inputs)?;
            for symbol in CORE_SYMBOLS {
                core.apply_input_observed(
                    rest_bar(symbol, 0, Ts(SYNTH_START + MINUTE + Dur::SECOND.0))?,
                    &mut sink,
                    &mut session,
                )?;
            }
            assert!(session.execute_ready(
                &mut core,
                &mut sink,
                Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0)
            )?);
            let at = Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0);
            core.apply_input_observed(rest_bar(Symbol::BTC, 1, at)?, &mut sink, &mut session)?;
            assert_eq!(session.pending_count(), 2);
            basis_file = session
                .capture_store_checkpoint(&core, &sink, at, limits)?
                .write_file(&origin, "state", limits.artifact)?;
            let basis = crypto_store::checkpoint::CheckpointBasis::prepare(
                &origin,
                &basis_file,
                limits.artifact,
                2 << 20,
            )?;
            session.record_store_checkpoint(
                &mut core,
                &sink,
                &origin,
                "state",
                at,
                crypto_runtime::live::recorder::checkpoint::RecorderCheckpointPublication {
                    limits,
                    basis: Some(&basis),
                },
            )?;
            checkpoint_seq = ledger.verify()?.last_seq;
            for symbol in CORE_SYMBOLS.into_iter().skip(1) {
                core.apply_input_observed(
                    rest_bar(symbol, 1, Ts(at.0 + Dur::SECOND.0))?,
                    &mut sink,
                    &mut session,
                )?;
            }
            assert!(session.execute_ready(
                &mut core,
                &mut sink,
                Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0)
            )?);
            assert_eq!(session.committed_cuts(), 2);
            assert_eq!(session.pending_count(), 0);
        }
        let expected_chain = *kernel.chain();
        let expected_summary = kernel.state().build_summary();
        let checkpoint_file = ledger
            .read_row(checkpoint_seq)?
            .and_then(|row| row.checkpoint())
            .and_then(|cp| cp.state)
            .ok_or("genuine recorder checkpoint pointer")?;
        let expected_ledger = ledger.verify()?;
        let original_prefix = sink.tape_writer().prefix()?;
        let original_next = sink.tape_writer().next_seq();
        let original_ingest_reservation = sink.tape_writer().reserved_ingest_end()?;
        // The readonly backup closes its actual writer before copying/sealing files. The
        // original CP still has the first cut and two pending BTC inputs; the second native
        // cut remains its committed suffix. This is not an abrupt-crash EOF recovery fixture.
        let closed = sink.close(Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0))?;
        assert_eq!(
            closed.rows_dropped_error, 0,
            "original native staging failed"
        );
        assert_eq!(closed.rows_dropped_watermark, 0);
        let sources = TapeReader::open(&active)?.scan()?;
        assert!(
            !sources.is_empty(),
            "original Tape hour must have native sources"
        );
        assert!(
            sources
                .iter()
                .all(|source| source.end == SegmentEnd::Terminated),
            "original native close must terminate every source: {sources:?}"
        );
        eprintln!(
            "checked cold fixture: original_writer_closed, sources={}, tape_next={}, native_cuts=2, checkpoint_cuts=1, checkpoint_pending=2",
            sources.len(),
            original_next
        );
        // Close the last SQL reader before the original SQL writer. A final read-only
        // connection cannot perform the writer's normal WAL checkpoint/sidecar cleanup.
        drop(ledger);
        drop(kernel);
        drop(prepared);
        for suffix in ["-wal", "-shm"] {
            let mut sidecar = config.ledger_path.clone().into_os_string();
            sidecar.push(suffix);
            let sidecar = std::path::PathBuf::from(sidecar);
            let status = std::fs::symlink_metadata(&sidecar);
            assert!(
                matches!(status, Err(ref error) if error.kind() == std::io::ErrorKind::NotFound),
                "original native writer closure left {suffix}: {status:?}"
            );
        }
        eprintln!("checked cold fixture: original_sql_readers_then_writer_closed, wal_shm_absent");
        let bounds = SealedTapeLimits {
            max_catalog_bytes: 1 << 20,
            max_source_bytes_per_hour: 1 << 20,
            max_parquet_bytes_per_hour: 1 << 20,
            ..crypto_runtime::live::recorder::start::RESIDENT_SEALED_TAPE_LIMITS
        };
        let archive = TapeArchiveOwner {
            root: origin.join("archive"),
            store: "tape".into(),
            bounds: ArchiveBounds {
                max_manifest_bytes: bounds.max_catalog_bytes,
                max_jobs: bounds.max_catalog_hours,
                max_sources: bounds.max_sources_per_hour,
                max_source_bytes: bounds.max_source_bytes_per_hour,
                max_rows: bounds.max_rows_per_hour,
                max_copy_bytes: bounds.max_parquet_bytes_per_hour,
                read_batch_rows: bounds.read_batch_rows,
            },
        };
        let mut tape = TapeWriter::open_with_archive(
            &active,
            &sealed,
            tape_options(),
            bounds.clone(),
            archive.clone(),
        )?;
        assert_eq!(tape.prefix()?, original_prefix);
        assert_eq!(tape.next_seq(), original_next);
        assert_eq!(tape.reserved_ingest_end()?, original_ingest_reservation);
        let next_hour = SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0 + Dur::HOUR.0;
        let now = Ts(next_hour + TAPE_SEAL_GRACE.0);
        let seal_budget = TapeSealBudget {
            zone: &zone,
            preflight: &preflight,
            free_space: &Free,
        };
        let certificate = tape.seal_closed_hour(
            &sealed,
            SegmentId::hour_of(Ts(SYNTH_START)),
            now,
            &bounds,
            &seal_budget,
        )?;
        assert_eq!(tape.prefix()?, original_prefix);
        assert_eq!(tape.next_seq(), original_next);
        assert_eq!(tape.reserved_ingest_end()?, original_ingest_reservation);
        eprintln!(
            "checked cold fixture: native_hour_sealed, sources={}, rows={}",
            certificate.sources.len(),
            certificate.rows
        );
        let date = SegmentId::hour_of(Ts(SYNTH_START)).day_dir()?;
        let request = ArchiveRequest {
            archive_root: archive.root.canonicalize()?,
            store: archive.store.clone(),
            partition: format!("year={}/month={}", &date[..4], &date[4..6]),
            class: RetentionClass::RawRolling,
            source_role: SourceRole::Original,
            policy_id: "cold-native-fixture".into(),
            schema_version: "crypto.v3.tape.v1".into(),
            sources: certificate
                .sources
                .iter()
                .map(|source| {
                    SegmentId {
                        seg: source.segment,
                        ..SegmentId::hour_of(Ts(SYNTH_START))
                    }
                    .path(&active)
                })
                .collect::<Result<_, _>>()?,
            source_removal_grace_ms: crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS,
            preflight: preflight.clone(),
        };
        tape.publish_verified_archive(certificate.first_seq, &request, &seal_budget, now)?;
        eprintln!("checked cold fixture: original_archive_published");
        tape.allocate_ingest_sequence(
            TapePolicy::default().ingest_sequence_block_size,
            Ts(next_hour),
        )?;
        tape.close()?;
        let rows = TapeReader::open_with_archive(&active, &sealed, &bounds, &archive)?
            .records()
            .collect::<Result<Vec<_>, _>>()?;
        let range = Some((
            1,
            rows.last().ok_or("original physical Tape suffix")?.tape_seq,
        ));
        eprintln!(
            "checked cold fixture: original_archive_tape_eof, rows={}",
            rows.len()
        );
        let cold = dir.path().join("cold");
        std::fs::create_dir_all(&cold)?;
        let mut receipt = ColdReplicaReceipt {
            format: COLD_REPLICA_FORMAT.into(),
            roots: vec![ColdReplicaRoot {
                origin_root: origin.clone(),
                replica_path: "kernel".into(),
            }],
            files: vec![],
        };
        let mut omitted = Vec::new();
        if packed {
            for file in [&aux_file, &basis_file] {
                crypto_store::checkpoint::pack_checkpoint(
                    &origin,
                    file,
                    &seed_file,
                    limits.artifact,
                    limits.artifact.max_file_bytes,
                    2 << 20,
                )?;
                omitted.push(file.path.clone());
            }
        }
        copy_tree(&origin, &origin, &cold, &mut receipt, &omitted)?;
        let checked = checked(&cold, &origin, &receipt, &config, &zone, &preflight)?;
        assert!(origin.starts_with(dir.path().canonicalize()?));
        std::fs::rename(&origin, dir.path().join("retained-original"))?;
        assert!(!origin.exists());
        assert!(ResidentConfig::read(&config_path, &origin).is_err());
        let ledger_policy = LedgerPolicy::default();
        let request = ColdResidentReadRequest {
            config_origin: &config_path,
            repository_origin: &origin,
            active_tape_origin: &active,
            sealed_tape_origin: &sealed,
            archive_owner: &archive,
            tape_limits: &bounds,
            tape_range: range,
            checkpoint_seq,
            ledger_policy: &ledger_policy,
            inbox_limits: InboxReadLimits {
                max_file_bytes: 1 << 20,
                max_rows: 100,
                max_text_bytes: 1 << 20,
                max_single_text_bytes: 65536,
                busy_timeout: std::time::Duration::from_secs(1),
            },
        };
        {
            let mut cold_owner = PreparedColdResident::read(&request, Arc::clone(&checked))?;
            assert_eq!(
                serde_json::to_value(cold_owner.config())?,
                serde_json::to_value(&config)?
            );
            assert_eq!(cold_owner.genesis(), &genesis);
            let recovered = cold_owner.recover()?;
            assert!(recovered.awaiting_market_reconciliation());
            assert!(recovered.has_sink_buffer_checkpoint());
            assert_eq!(recovered.checkpoint_cut_count(), 1);
            assert_eq!(recovered.completed_steps(), 2);
            assert_eq!(recovered.kernel().chain(), &expected_chain);
            assert_eq!(recovered.kernel().state().build_summary(), expected_summary);
            assert!(
                recovered
                    .durable_pending_snapshot(
                        Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0),
                        owner
                    )?
                    .pending
                    .is_empty()
            );
        }
        assert_eq!(
            LedgerReader::open_with_cold_replica(
                &config.ledger_path,
                &ledger_policy,
                Arc::clone(&checked)
            )?
            .verify()?,
            expected_ledger
        );
        // No partial original is a fresh-load opportunity, even with a prechecked receipt.
        for path in [
            &config.genesis_path,
            &config.origin_path,
            &config.checkpoint_root.join(seed_file.path),
            &config.checkpoint_root.join(if packed {
                crypto_store::checkpoint::packed_checkpoint_path(&aux_file)
            } else {
                aux_file.path
            }),
            &config.checkpoint_root.join(checkpoint_file.path),
            &config.checkpoint_root.join(if packed {
                crypto_store::checkpoint::packed_checkpoint_path(&basis_file)
            } else {
                basis_file.path
            }),
        ] {
            let physical = checked.read_file(path)?;
            let retained = dir.path().join("temporarily-retained-file");
            std::fs::rename(&physical, &retained)?;
            assert!(
                PreparedColdResident::read(&request, Arc::clone(&checked)).is_err(),
                "missing {path:?}"
            );
            std::fs::rename(&retained, &physical)?;
        }
        for name in ["entry-limit.toml", "text-limit.toml"] {
            let bounded_config = origin.join(name);
            let bounded_request = ColdResidentReadRequest {
                config_origin: &bounded_config,
                ..request
            };
            let refusal = PreparedColdResident::read(&bounded_request, Arc::clone(&checked))
                .err()
                .ok_or("caller budget unexpectedly allowed original owners")?
                .to_string();
            // Native auxiliary owner bounds clamp each frame/scalar before aggregate budgets.
            let expected_fence = if packed && name == "text-limit.toml" {
                "basis path bytes"
            } else if name == "entry-limit.toml" {
                "frame rows"
            } else {
                "scalar bytes"
            };
            assert!(refusal.contains(expected_fence), "{name}: {refusal}");
        }
        Ok(())
    }
}
