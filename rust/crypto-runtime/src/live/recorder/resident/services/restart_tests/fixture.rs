//! Bounded native stores and source owners for restart contracts.
use super::*;

struct Space;
impl FreeSpaceProbe for Space {
    fn read_available_bytes(&self, _: &std::path::Path) -> std::io::Result<u64> {
        Ok(500 << 30)
    }
}
pub(super) fn input_policy() -> DecisionInputPolicy {
    let p = RecorderPolicy::initial();
    DecisionInputPolicy {
        barrier: crypto_data::barrier::BarrierPolicy::INITIAL,
        max_pending_events: 64,
        max_pending_bytes: 65536,
        retained_minutes: 16,
        official_mark_window: p.mark_official_window,
        mark_close_grace: p.rollup_close_grace,
    }
}
pub(super) fn sources() -> Fallible<Vec<OwnedSymbolSource<'static>>> {
    CORE_SYMBOLS
        .into_iter()
        .map(|symbol| {
            let mut fields =
                kernel_fixture::minute_bar(SYNTH_START - MINUTE, 100.0, 110.0, 90.0, 100.0)?
                    .into_fields();
            fields.series_id.symbol = symbol;
            let bar = crypto_domain::bar::Bar::try_from(fields)?;
            let mut book = crate::dump::book::BarBook::new(Venue::BinanceUm, symbol)?;
            book.apply_minute(bar)?;
            Ok(OwnedSymbolSource {
                symbol,
                book,
                history_start: Ts(SYNTH_START - MINUTE),
                last_close: Ts(SYNTH_START),
                context: &crate::replay::context::EMPTY_CONTEXT,
                limits: crypto_map::producers::StreamLimits {
                    max_bars_per_tf: 1024,
                    max_zones: 4096,
                    max_revisions: 16384,
                    max_live_members: 4096,
                },
            })
        })
        .collect()
}
pub(super) fn limits() -> RecorderCheckpointLimits {
    let owner = SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1 << 20,
    };
    RecorderCheckpointLimits {
        artifact: crypto_store::checkpoint::CheckpointLimits {
            max_file_bytes: 64 << 20,
            max_frame_bytes: 4 << 20,
            max_frame_uncompressed_bytes: 4 << 20,
            max_tokens: 1_000_000,
            max_text_bytes: 32 << 20,
            max_scalar_bytes: 65536,
            max_depth: 128,
            frame_rows: 4096,
            frame_text_bytes: 65536,
        },
        kernel: crate::kernel::snapshot::KernelSnapshotLimits {
            owner,
            campaign: crate::kernel::state::snapshot::CampaignSnapshotLimits {
                max_entries: owner.max_entries,
                max_string_bytes: owner.max_string_bytes,
                protection: crypto_shadow::protection::ProtectionSnapshotLimits {
                    max_pending_minutes: 1000,
                    max_line_history: 1000,
                    max_filled_versions: 1000,
                },
            },
        },
        live: owner,
    }
}
fn preflight() -> Preflight {
    Preflight {
        min_free: ByteSize(10 << 30),
        write_multiplier: DecimalMilli(1500),
    }
}
pub(super) fn store(root: &std::path::Path) -> Fallible<StoreRollupSink> {
    Ok(StoreRollupSink::open(
        crate::live::recorder::sink::StoreSinkConfig {
            lake_root: root.join("lake"),
            tape_root: root.join("tape"),
            producer: "restart-admission-fixture".into(),
            capture_id: "restart-admission-fixture".into(),
            preflight: preflight(),
            staging_zone: ZoneCap {
                zone: "Z7".into(),
                cap_bytes: 128 << 20,
            },
            tape: TapeOptions {
                owner: LockOwner::current("restart-admission-fixture"),
                policy: TapePolicy::default(),
                zone: ZoneCap {
                    zone: "Z2".into(),
                    cap_bytes: 128 << 20,
                },
                sealed_through: 0,
            },
            window: Dur::HOUR,
        },
        &RecorderPolicy::initial(),
        Box::new(Space),
    )?)
}
pub(super) fn guard(root: &std::path::Path) -> Fallible<HoldoutLedger> {
    let mut row = crypto_domain::canonical::encode_canonical(&serde_json::json!({
        "schema":"crypto.v3.holdout_ledger.v1", "seq":1, "prev_sha256":"0".repeat(64),
        "kind":"BURNED", "id":"SYNTHETIC-RESTART", "identity":null, "unit":null,
        "venue":"*", "symbols":CORE_SYMBOLS, "reason":"fabricated restart fixture",
        "source":"resident/services/restart_tests", "created_at_us":SYNTH_START,
        "window":{"t0_us":SYNTH_START-MINUTE,"t1_us":SYNTH_START+16*MINUTE,"end_open":false}
    }))?;
    row.push(b'\n');
    let path = root.join("holdout.jsonl");
    std::fs::write(&path, row)?;
    Ok(HoldoutLedger::load(&path)?)
}
pub(super) fn services(root: &std::path::Path) -> Fallible<ResidentServices> {
    let writer = ReadModelWriter::open(
        &root.join("readmodel"),
        ReadModelPolicy::default(),
        preflight(),
        Box::new(Space),
        LockOwner::current("restart-fixture"),
    )?;
    let publisher = ProjectionPublisher::new(writer, Digest32([0; 32]), Default::default())?;
    let (_, watermark) = watch::channel(Watermark::W0);
    // No architecture file exists in this fixture: accidental full publication must fail.
    let storage = crypto_store::retention::parse_storage_policy(&std::fs::read_to_string(
        kernel_fixture::repo_root().join("config/v3/storage_policy.toml"),
    )?)?;
    Ok(ResidentServices::new(
        publisher,
        ControlReader::new(
            root.join("inbox.sqlite3"),
            crate::live::recorder::resident::command::read_resident_inbox_limits(),
        ),
        watermark,
        root.to_path_buf(),
        "state".into(),
        limits(),
        Dur::HOUR,
        storage,
        root.join("missing-architecture.md"),
        root.to_path_buf(),
        guard(root)?,
        1,
    )?)
}
pub(super) fn config() -> Fallible<KernelConfig> {
    let mut config = kernel_fixture::synthetic_config()?;
    for symbol in CORE_SYMBOLS {
        config.specs.insert(
            symbol,
            crate::perf::campaign::build_spec(Venue::BinanceUm, symbol, &config.mmr)?,
        );
    }
    config.package_registry = crate::strategy_registry::PackageRegistry::create(
        crypto_scenario::bundle::BundleCatalog::default(),
        crate::strategy_registry::RegistryContext {
            available: crypto_domain::strategy::AvailablePrimitives::v3_initial(
                crate::replay::kernel_run::KERNEL_ENGINE_VERSION,
            ),
            common_policy_hash: crypto_domain::ids::canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(
                    config.policies.scenario,
                    crypto_scenario::recipe::CampaignCommonBounds::INITIAL,
                ),
            )?,
            policy_fingerprint: Digest32([3; 32]),
            config_hash: config.config_hash,
            symbols: CORE_SYMBOLS.into_iter().collect(),
            scenario_tfs: config.stfs.iter().copied().collect(),
            capabilities: Default::default(),
            purpose: crate::strategy_registry::AdmissionPurpose::FrameworkQualification,
        },
        crate::strategy_registry::RegistryLimits {
            max_package_versions: 8,
            max_frozen_bytes: 1 << 20,
            max_active: 8,
            max_command_receipts: 8,
            max_request_bytes: 8192,
        },
        Default::default(),
    )?;
    Ok(config)
}

pub(super) struct Allow;
impl crypto_store::lake::LakeReadGuard for Allow {
    fn validate_read(
        &self,
        _: crypto_domain::symbol::Symbol,
        _: i64,
        _: i64,
    ) -> Result<(), String> {
        Ok(())
    }
}
