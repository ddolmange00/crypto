//! Read-only cold assembly and guarded publication of immutable original input owners.
use super::*;
use crate::live::recorder::resident::{OriginalAuxiliaryInputs, ResidentOrigin};
use crypto_store::retention::FreeSpaceProbe;

const GENESIS_BYTES: usize = 128 << 10;
const ORIGIN_BYTES: usize = 256 << 10;

pub(super) fn read_pinned(config: &ResidentConfig) -> Result<Option<ResidentOrigin>, LiveError> {
    if config.origin_path.try_exists().map_err(fail)? {
        let original = ResidentOrigin::read(&config.origin_path, ORIGIN_BYTES).map_err(fail)?;
        if config.genesis_path.try_exists().map_err(fail)? {
            ResidentGenesis::read(&config.genesis_path, GENESIS_BYTES)
                .map_err(fail)?
                .validate_match(original.genesis())
                .map_err(fail)?;
        } else if config.ledger_path.try_exists().map_err(fail)? {
            return Err(fail("ledger exists without original resident genesis"));
        }
        Ok(Some(original))
    } else if config.genesis_path.try_exists().map_err(fail)?
        || config.ledger_path.try_exists().map_err(fail)?
    {
        Err(fail(
            "resident genesis/ledger lacks authenticated original input artifacts",
        ))
    } else {
        Ok(None)
    }
}

pub(super) fn prepare(
    config: &ResidentConfig,
    pinned: Option<&ResidentOrigin>,
    control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Result<PreparedResident, LiveError> {
    prepare_with_locations(config, pinned, None, control)
}

impl PreparedResident {
    /// Read only the authenticated owners of an existing run. This never loads today's lake
    /// or publishes a replacement genesis; callers must keep the original writer closed.
    pub fn read_original(
        config: &ResidentConfig,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<Self, LiveError> {
        control.check().map_err(fail)?;
        let original = read_pinned(config)?
            .ok_or_else(|| fail("read-only recovery requires existing original inputs"))?;
        ResidentGenesis::read(&config.genesis_path, GENESIS_BYTES)
            .map_err(fail)?
            .validate_match(original.genesis())
            .map_err(fail)?;
        prepare(config, Some(&original), control)
    }

    /// Required authenticated originals; a missing replica never triggers fresh source loading.
    pub fn prepare_with_cold_replica(
        config: &ResidentConfig,
        replica: &crypto_store::retention::CheckedColdReplica,
    ) -> Result<Self, LiveError> {
        let original = ResidentOrigin::read(
            &replica.read_file(&config.origin_path).map_err(fail)?,
            ORIGIN_BYTES,
        )
        .map_err(fail)?;
        ResidentGenesis::read(
            &replica.read_file(&config.genesis_path).map_err(fail)?,
            GENESIS_BYTES,
        )
        .map_err(fail)?
        .validate_match(original.genesis())
        .map_err(fail)?;
        prepare_with_locations(
            config,
            Some(&original),
            Some(replica),
            &crypto_store::checkpoint::CheckpointReadControl::default(),
        )
    }
}

fn prepare_with_locations(
    config: &ResidentConfig,
    pinned: Option<&ResidentOrigin>,
    replica: Option<&crypto_store::retention::CheckedColdReplica>,
    control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Result<PreparedResident, LiveError> {
    let mut spec = config.spec();
    let (seed, auxiliary) = if let Some(original) = pinned {
        let limits = checkpoint_limits(config);
        let root = match replica {
            Some(replica) => {
                let root = replica.read_root(&config.checkpoint_root).map_err(fail)?;
                for file in [original.auxiliary(), original.seed()] {
                    for physical in crypto_store::checkpoint::checkpoint_physical_files(
                        &root,
                        file,
                        limits.artifact,
                    )
                    .map_err(fail)?
                    {
                        replica
                            .read_file(&config.checkpoint_root.join(&physical.path))
                            .map_err(fail)?;
                    }
                }
                root
            }
            None => config.checkpoint_root.clone(),
        };
        let auxiliary = OriginalAuxiliaryInputs::read_artifact_selected(
            &mut spec,
            &root,
            original.auxiliary(),
            original.genesis(),
            limits.artifact,
            limits.live,
            control,
        )
        .map_err(fail)?;
        let seed = ResidentSeed::read_artifact_controlled(
            &spec,
            &root,
            original.seed(),
            original.genesis(),
            limits.artifact,
            limits.live,
            control,
        )
        .map_err(fail)?;
        if seed.history_starts != config.starts() {
            return Err(fail("resident original history starts changed"));
        }
        (seed, auxiliary)
    } else {
        let setup = crate::strategy_registry::bootstrap::RegistrySetup::load(
            &spec.registry_manifest,
            &spec.strategies_root,
        )
        .map_err(fail)?;
        crate::replay::context::data_axes::DataAxisSwitches::from_providers(
            setup.read_selected_context_providers().map_err(fail)?,
        )
        .apply(&mut spec.policies.context);
        // Lanes = configured sTFs ∪ every active binding's `scenario_tfs` (D-50, as perf replay).
        spec.stfs = setup.compute_run_stfs(&spec.stfs);
        let auxiliary = OriginalAuxiliaryInputs::load_with_registry(&spec, setup).map_err(fail)?;
        (
            ResidentSeed::load(&spec, config.starts()).map_err(fail)?,
            auxiliary,
        )
    };
    control.check().map_err(fail)?;
    let prepared = PreparedResident::prepare_with_original(
        &spec,
        seed,
        config.policy(),
        pinned.map(ResidentOrigin::genesis),
        Some(auxiliary),
    )
    .map_err(fail)?;
    control.check().map_err(fail)?;
    Ok(prepared)
}

/// Publish original owners before the assembler consumes them, then the complete pointer.
/// An interrupted pointer→genesis publication can resume from these originals without a lake read.
pub(super) fn publish_original_inputs(
    config: &ResidentConfig,
    storage: &StoragePolicy,
    root: &Path,
    probe: &dyn FreeSpaceProbe,
) -> Result<PreparedResident, LiveError> {
    validate_original_budget(config, storage, root, probe)?;
    let mut spec = config.spec();
    let setup = crate::strategy_registry::bootstrap::RegistrySetup::load(
        &spec.registry_manifest,
        &spec.strategies_root,
    )
    .map_err(fail)?;
    crate::replay::context::data_axes::DataAxisSwitches::from_providers(
        setup.read_selected_context_providers().map_err(fail)?,
    )
    .apply(&mut spec.policies.context);
    // Lanes = configured sTFs ∪ every active binding's `scenario_tfs` (D-50, as perf replay).
    spec.stfs = setup.compute_run_stfs(&spec.stfs);
    let mut seed = ResidentSeed::load(&spec, config.starts()).map_err(fail)?;
    let auxiliary = OriginalAuxiliaryInputs::load_with_registry(&spec, setup).map_err(fail)?;
    let limits = checkpoint_limits(config);
    let original_dir = format!("{}/original", config.checkpoint_directory);
    let seed_file = seed
        .publish_artifact(
            &spec,
            &config.checkpoint_root,
            &original_dir,
            limits.artifact,
        )
        .map_err(fail)?;
    let auxiliary_file = auxiliary
        .publish_artifact(
            &spec,
            &config.checkpoint_root,
            &original_dir,
            limits.artifact,
        )
        .map_err(fail)?;
    let prepared = PreparedResident::prepare_with_original(
        &spec,
        seed,
        config.policy(),
        None,
        Some(auxiliary),
    )
    .map_err(fail)?;
    let original = ResidentOrigin::create(prepared.genesis().clone(), seed_file, auxiliary_file)
        .map_err(fail)?;
    std::fs::create_dir_all(
        config
            .origin_path
            .parent()
            .ok_or_else(|| fail("origin parent missing"))?,
    )
    .map_err(fail)?;
    original
        .publish(&config.origin_path, ORIGIN_BYTES)
        .map_err(fail)?;
    Ok(prepared)
}

pub(super) fn validate_original_budget(
    config: &ResidentConfig,
    storage: &StoragePolicy,
    root: &Path,
    probe: &dyn FreeSpaceProbe,
) -> Result<(), LiveError> {
    // Seed, auxiliary and the initial genuine zero-cut full checkpoint all need space.
    let planned = config
        .max_checkpoint_file_bytes
        .checked_mul(3)
        .and_then(|n| n.checked_add((2 * GENESIS_BYTES + 2 * ORIGIN_BYTES) as u64))
        .ok_or_else(|| fail("original input publication budget overflow"))?;
    super::super::checkpoint_budget::validate_publication(
        storage,
        &config.architecture,
        root,
        planned,
        probe,
    )
}

pub(super) fn checkpoint_limits(config: &ResidentConfig) -> RecorderCheckpointLimits {
    config.checkpoint_limits()
}

impl ResidentConfig {
    /// The same artifact and owner ceilings for resident boot and read-only diagnostics.
    pub fn checkpoint_limits(&self) -> RecorderCheckpointLimits {
        let config = self;
        let entries = config.max_snapshot_entries;
        let text = config.max_snapshot_text_bytes;
        let owner = SnapshotLimits {
            max_entries: entries,
            max_string_bytes: text,
        };
        RecorderCheckpointLimits {
            artifact: CheckpointLimits {
                max_file_bytes: config.max_checkpoint_file_bytes,
                max_frame_bytes: config.max_checkpoint_file_bytes.min(4 << 20),
                max_frame_uncompressed_bytes: 4 << 20,
                max_tokens: config.max_checkpoint_tokens,
                max_text_bytes: text as u64,
                max_scalar_bytes: 65536,
                max_depth: 128,
                frame_rows: 4096,
                frame_text_bytes: 65536,
            },
            kernel: KernelSnapshotLimits {
                owner,
                campaign: CampaignSnapshotLimits {
                    max_entries: entries,
                    max_string_bytes: text,
                    protection: ProtectionSnapshotLimits {
                        max_pending_minutes: entries,
                        max_line_history: entries,
                        max_filled_versions: entries,
                    },
                },
            },
            live: owner,
        }
    }
}
