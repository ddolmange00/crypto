//! Caller-pinned read-only native recovery. Control policy and origin identity are separate.
use std::fs::File;
use std::io::{Read, Write};
use std::path::{Component, Path, PathBuf};
use std::process::ExitCode;
use std::sync::Arc;

use anyhow::{Context, bail, ensure};
use clap::Args;
use crypto_domain::ids::Digest32;
use crypto_runtime::archive::find_policy_store;
use crypto_runtime::live::recorder::checkpoint::recovery::RecorderRecovery;
use crypto_runtime::live::recorder::resident::ResidentOrigin;
use crypto_runtime::live::recorder::resident::cold_recovery::{
    ColdResidentReadRequest, PreparedColdResident,
};
use crypto_runtime::live::recorder::resident::command::{
    read_resident_inbox_limits, validate_storage_paths,
};
use crypto_runtime::live::recorder::resident::config::ResidentConfig;
use crypto_runtime::live::recorder::sink::StoreSinkConfig;
use crypto_runtime::live::recorder::start::{
    ResidentTapeArchive, build_resident_archive_tape_owner, build_store_sink_config,
};
use crypto_runtime::maintain::arch_table::{evaluate_arch_mismatches, read_arch_store_rows};
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::LedgerPolicy;
use crypto_store::retention::{
    CheckedColdReplica, ColdReplicaBudget, StoragePolicy, SystemFreeSpaceProbe,
    compute_file_sha256, parse_storage_policy, validate_storage_policy,
};
use serde_json::{Value, json};

#[derive(Debug, Args)]
pub struct ColdVerifyArgs {
    /// Approved physical replica; contains the externally pinned _cold_replica.json.
    #[arg(long)]
    replica_root: PathBuf,
    /// Plain SHA256 supplied independently of the replica receipt.
    #[arg(long, value_parser = parse_digest)]
    receipt_sha256: Digest32,
    /// Immutable absolute origin string. Never canonicalized or tested for existence.
    #[arg(long)]
    repository_origin: PathBuf,
    /// Normal repository-relative original config path; not a current-host config.
    #[arg(long)]
    config_origin: PathBuf,
    #[arg(long, value_parser = parse_digest)]
    config_sha256: Digest32,
    /// Physical ledger row containing the original full checkpoint pointer.
    #[arg(long)]
    checkpoint_seq: u64,
    /// Native tagged artifact-pointer digest; receipt file hashes use plain SHA256.
    #[arg(long, value_parser = parse_digest)]
    checkpoint_sha256: Digest32,
    /// Original full physical Tape range must begin at 1.
    #[arg(long)]
    tape_first: u64,
    #[arg(long)]
    tape_last: u64,
    /// Native tagged physical-prefix digest at EOF, not a file SHA256.
    #[arg(long, value_parser = parse_digest)]
    tape_prefix_digest: Digest32,
    #[arg(long, value_parser = parse_digest)]
    expected_run_key: Digest32,
    #[arg(long)]
    expected_ledger_last_seq: u64,
    /// Chained transition ordinal, distinct from the physical ledger row seq.
    #[arg(long)]
    expected_ledger_chain_seq: u64,
    #[arg(long, value_parser = parse_digest)]
    expected_ledger_chain_head: Digest32,
    /// Accessible current-host trusted control root; its files never come from the receipt.
    #[arg(long)]
    policy_root: PathBuf,
    /// Normal path relative to --policy-root, defining the original owner ceilings.
    #[arg(long)]
    policy: PathBuf,
    #[arg(long)]
    arch: PathBuf,
    /// Independently trusted resident config used only as resource ceilings.
    #[arg(long)]
    budget_config: PathBuf,
}

struct ControlAuthority {
    resources: ResidentConfig,
    storage: StoragePolicy,
    policy_path: PathBuf,
    arch_path: PathBuf,
    budget_path: PathBuf,
}

struct OriginOwners {
    sink: StoreSinkConfig,
    tape: ResidentTapeArchive,
}

struct InventoryBounds {
    zone: ZoneCap,
    max_file_bytes: u64,
}

struct ReportContext<'a, 'native> {
    args: &'a ColdVerifyArgs,
    control: &'a ControlAuthority,
    config: &'a ResidentConfig,
    original: &'a ResidentOrigin,
    replica: &'a CheckedColdReplica,
    bounds: &'a InventoryBounds,
    recovery: &'a RecorderRecovery<'native>,
}

fn parse_digest(text: &str) -> Result<Digest32, String> {
    Digest32::from_hex(text).map_err(|error| error.to_string())
}

/// This is the same native sinkless factory and single physical recovery pass as the API.
pub fn execute_cold_verify(args: &ColdVerifyArgs) -> anyhow::Result<ExitCode> {
    validate_pins(args)?;
    let control = read_control_authority(args)?;
    let owners = build_origin_owners(&control.storage, &args.repository_origin)?;
    let bounds = build_inventory_bounds(&control, &owners)?;
    let replica = Arc::new(read_replica(args, &control, &bounds)?);
    let config_origin = args.repository_origin.join(&args.config_origin);
    let config = read_original_config(args, &config_origin, &replica, &control.resources)?;
    validate_storage_paths(&config, &control.storage, &args.repository_origin)?;
    ensure!(
        config.lake_root == owners.sink.lake_root,
        "original lake owner differs"
    );
    let mut prepared = read_native_owner(args, &config_origin, &owners, &replica)?;
    let original = ResidentOrigin::read(
        &replica.read_file(&config.origin_path)?,
        control.resources.max_snapshot_text_bytes,
    )?;
    original.genesis().validate_match(prepared.genesis())?;
    let recovery = prepared.recover()?;
    validate_recovered_pins(args, &recovery)?;
    let report = build_report(&ReportContext {
        args,
        control: &control,
        config: &config,
        original: &original,
        replica: &replica,
        bounds: &bounds,
        recovery: &recovery,
    })?;
    let mut stdout = std::io::stdout().lock();
    serde_json::to_writer(&mut stdout, &report)?;
    writeln!(stdout)?;
    Ok(ExitCode::SUCCESS)
}

fn read_native_owner(
    args: &ColdVerifyArgs,
    config_origin: &Path,
    owners: &OriginOwners,
    replica: &Arc<CheckedColdReplica>,
) -> anyhow::Result<PreparedColdResident> {
    let ledger_policy = LedgerPolicy::default();
    let request = ColdResidentReadRequest {
        config_origin,
        repository_origin: &args.repository_origin,
        active_tape_origin: &owners.sink.tape_root,
        sealed_tape_origin: &owners.tape.sealed_root,
        archive_owner: &owners.tape.archive,
        tape_limits: &owners.tape.limits,
        tape_range: Some((args.tape_first, args.tape_last)),
        checkpoint_seq: args.checkpoint_seq,
        ledger_policy: &ledger_policy,
        inbox_limits: read_resident_inbox_limits(),
    };
    let prepared = PreparedColdResident::read(&request, Arc::clone(replica))?;
    ensure!(
        prepared.genesis().run_key().0 == args.expected_run_key,
        "original RunKey pin differs"
    );
    Ok(prepared)
}

fn validate_pins(args: &ColdVerifyArgs) -> anyhow::Result<()> {
    ensure!(
        args.checkpoint_seq > 0,
        "checkpoint physical seq must be positive"
    );
    ensure!(
        args.tape_first == 1 && args.tape_last >= 1,
        "native Tape range must start at 1"
    );
    ensure!(
        args.expected_ledger_last_seq >= args.checkpoint_seq,
        "ledger tail precedes checkpoint"
    );
    ensure!(
        args.expected_ledger_chain_seq <= args.expected_ledger_last_seq,
        "chain ordinal exceeds physical tail"
    );
    ensure!(
        args.repository_origin.is_absolute(),
        "repository origin must be absolute"
    );
    ensure!(
        !has_dot_components(&args.repository_origin),
        "repository origin has dot components"
    );
    validate_relative_path(&args.config_origin)
}

fn has_dot_components(path: &Path) -> bool {
    path.as_os_str()
        .as_encoded_bytes()
        .split(|byte| *byte == b'/' || (cfg!(windows) && *byte == b'\\'))
        .any(|part| part == b"." || part == b"..")
}

fn validate_relative_path(path: &Path) -> anyhow::Result<()> {
    ensure!(
        !path.as_os_str().is_empty()
            && !has_dot_components(path)
            && path
                .components()
                .all(|part| matches!(part, Component::Normal(_))),
        "normal relative path required"
    );
    Ok(())
}

pub(super) fn read_control_file(
    root: &Path,
    relative: &Path,
    replica: Option<&Path>,
) -> anyhow::Result<PathBuf> {
    validate_relative_path(relative)?;
    let path = root
        .join(relative)
        .canonicalize()
        .with_context(|| format!("trusted control file {}", relative.display()))?;
    ensure!(
        path.starts_with(root)
            && replica.is_none_or(|replica| !path.starts_with(replica))
            && path.is_file(),
        "trusted control file escapes its root or comes from the replica"
    );
    Ok(path)
}

fn read_bounded_text(path: &Path, maximum: usize) -> anyhow::Result<String> {
    let limit = u64::try_from(maximum)?
        .checked_add(1)
        .context("trusted control text budget overflow")?;
    let mut bytes = Vec::new();
    File::open(path)?.take(limit).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= maximum, "trusted control text byte limit");
    Ok(String::from_utf8(bytes)?)
}

fn read_control_authority(args: &ColdVerifyArgs) -> anyhow::Result<ControlAuthority> {
    // Only this explicitly supplied current-host authority is resolved physically.
    let root = args
        .policy_root
        .canonicalize()
        .context("trusted control root")?;
    ensure!(root.is_dir(), "trusted control root must be a directory");
    let replica_root = args
        .replica_root
        .canonicalize()
        .context("approved replica root")?;
    ensure!(
        !root.starts_with(&replica_root),
        "trusted control root comes from the replica"
    );
    let budget_path = read_control_file(&root, &args.budget_config, Some(&replica_root))?;
    let resources = ResidentConfig::read_resource_config(&budget_path)?;
    let policy_path = read_control_file(&root, &args.policy, Some(&replica_root))?;
    let arch_path = read_control_file(&root, &args.arch, Some(&replica_root))?;
    let storage =
        read_storage_authority(&policy_path, &arch_path, resources.max_snapshot_text_bytes)?;
    Ok(ControlAuthority {
        resources,
        storage,
        policy_path,
        arch_path,
        budget_path,
    })
}

pub(super) fn read_storage_authority(
    policy_path: &Path,
    arch_path: &Path,
    max_text_bytes: usize,
) -> anyhow::Result<StoragePolicy> {
    let storage = parse_storage_policy(&read_bounded_text(policy_path, max_text_bytes)?)?;
    let defects = validate_storage_policy(&storage);
    ensure!(
        defects.is_empty(),
        "trusted storage policy defects: {defects:?}"
    );
    let arch = read_arch_store_rows(&read_bounded_text(arch_path, max_text_bytes)?)
        .map_err(anyhow::Error::msg)?;
    let comparison = evaluate_arch_mismatches(&storage, &arch);
    ensure!(
        comparison.mismatches.is_empty(),
        "trusted ARCH/policy mismatch: {:?}",
        comparison.mismatches
    );
    Ok(storage)
}

fn build_origin_owners(storage: &StoragePolicy, origin: &Path) -> anyhow::Result<OriginOwners> {
    // Pure original-namespace builders, never StoreRollupSink::open or a storage census.
    let sink = build_store_sink_config(storage, origin, "cold-verify")?;
    let tape = build_resident_archive_tape_owner(storage, origin, &sink)?;
    Ok(OriginOwners { sink, tape })
}

fn read_owner_ceiling(storage: &StoragePolicy, id: &str) -> anyhow::Result<u64> {
    let row = find_policy_store(storage, id)?;
    let zone = match row.cap.zone.as_deref() {
        Some(id) => Some(
            storage
                .zones
                .iter()
                .find(|zone| zone.id == id)
                .with_context(|| format!("trusted owner {id} zone missing"))?
                .cap
                .0,
        ),
        None => None,
    };
    let bytes = match (row.cap.bytes, zone) {
        (Some(bytes), Some(zone)) => bytes.0.min(zone),
        (Some(bytes), None) => bytes.0,
        (None, Some(zone)) => zone,
        (None, None) => bail!("trusted owner {id} has no byte ceiling"),
    };
    ensure!(bytes > 0, "trusted owner {id} has zero byte ceiling");
    Ok(bytes)
}

fn build_inventory_bounds(
    control: &ControlAuthority,
    owners: &OriginOwners,
) -> anyhow::Result<InventoryBounds> {
    let tier = owners.tape.admission.tier_cap_bytes;
    let total = control
        .storage
        .budget_total
        .0
        .checked_add(tier)
        .context("trusted global inventory ceiling overflow")?;
    // A global receipt bound is not proof of usage under each original writer zone/tier cap.
    let max_file_bytes = control
        .resources
        .max_checkpoint_file_bytes
        .max(read_owner_ceiling(&control.storage, "a")?)
        .max(owners.sink.tape.zone.cap_bytes)
        .max(tier);
    Ok(InventoryBounds {
        zone: ZoneCap {
            zone: control.storage.policy_id.clone(),
            cap_bytes: total,
        },
        max_file_bytes,
    })
}

fn read_replica(
    args: &ColdVerifyArgs,
    control: &ControlAuthority,
    bounds: &InventoryBounds,
) -> anyhow::Result<CheckedColdReplica> {
    Ok(CheckedColdReplica::read(
        &args.replica_root,
        std::slice::from_ref(&args.repository_origin),
        &args.receipt_sha256.to_hex(),
        &ColdReplicaBudget {
            max_receipt_bytes: u64::try_from(control.resources.max_snapshot_text_bytes)?,
            max_files: control.resources.max_snapshot_entries,
            max_file_bytes: bounds.max_file_bytes,
            max_text_bytes: control.resources.max_snapshot_text_bytes,
            zone: &bounds.zone,
            preflight: &control.storage.preflight,
            free_space: &SystemFreeSpaceProbe,
        },
    )?)
}

fn read_original_config(
    args: &ColdVerifyArgs,
    origin: &Path,
    replica: &CheckedColdReplica,
    ceiling: &ResidentConfig,
) -> anyhow::Result<ResidentConfig> {
    let (sha256, _) = compute_file_sha256(&replica.read_file(origin)?)?;
    ensure!(
        sha256 == args.config_sha256.to_hex(),
        "original config SHA256 pin differs"
    );
    let config = ResidentConfig::read_with_cold_replica(origin, &args.repository_origin, replica)?;
    validate_resource_ceilings(&config, ceiling)?;
    Ok(config)
}

fn validate_resource_ceilings(
    config: &ResidentConfig,
    ceiling: &ResidentConfig,
) -> anyhow::Result<()> {
    macro_rules! check_ceiling {
        ($($field:ident).+) => {
            ensure!(config.$($field).+ <= ceiling.$($field).+,
                "original resource {} exceeds independent caller ceiling", stringify!($($field).+));
        };
    }
    check_ceiling!(stream.max_bars_per_tf);
    check_ceiling!(stream.max_zones);
    check_ceiling!(stream.max_revisions);
    check_ceiling!(stream.max_live_members);
    check_ceiling!(max_pending_events);
    check_ceiling!(max_pending_bytes);
    check_ceiling!(retained_minutes);
    check_ceiling!(max_checkpoint_file_bytes);
    check_ceiling!(max_checkpoint_tokens);
    check_ceiling!(max_snapshot_entries);
    check_ceiling!(margin_source_limit);
    check_ceiling!(max_snapshot_text_bytes);
    Ok(())
}

fn validate_recovered_pins(
    args: &ColdVerifyArgs,
    recovery: &RecorderRecovery<'_>,
) -> anyhow::Result<()> {
    let pointer = recovery.read_checkpoint_pointer();
    let checkpoint = pointer
        .checkpoint()
        .context("native checkpoint pointer body missing")?;
    let file = checkpoint
        .state
        .context("native full checkpoint file missing")?;
    ensure!(
        pointer.seq == args.checkpoint_seq && file.sha256 == args.checkpoint_sha256,
        "native checkpoint pin differs"
    );
    let ledger = recovery.verified_ledger_tail();
    ensure!(
        ledger.last_seq == args.expected_ledger_last_seq,
        "native ledger physical tail pin differs"
    );
    ensure!(
        ledger.chain.last_seq == args.expected_ledger_chain_seq
            && ledger.chain.head == args.expected_ledger_chain_head,
        "native ledger chain pin differs"
    );
    let tape = recovery.verified_tape_prefix();
    ensure!(
        recovery.verified_tape_range() == Some((args.tape_first, args.tape_last))
            && tape.first_seq == 1
            && tape.digest == args.tape_prefix_digest,
        "native Tape EOF prefix pin differs"
    );
    Ok(())
}

fn build_report(context: &ReportContext<'_, '_>) -> anyhow::Result<Value> {
    let recovery = context.recovery;
    let pointer = recovery.read_checkpoint_pointer();
    let checkpoint = pointer
        .checkpoint()
        .context("verified checkpoint metadata missing")?;
    let ledger = recovery.verified_ledger_tail();
    let inputs = recovery.inputs();
    let original = context.original;
    Ok(json!({
        "schema":"crypto.v3.cold_verify.v1", "status":"VERIFIED_READ_ONLY",
        "receipt_sha256":context.replica.receipt_sha256(),
        "original_namespace":{"repository":context.args.repository_origin,
            "config":context.args.repository_origin.join(&context.args.config_origin),
            "config_sha256":context.args.config_sha256,
            "lake_root":context.config.lake_root, "ledger":context.config.ledger_path,
            "checkpoint_root":context.config.checkpoint_root,
            "genesis":context.config.genesis_path, "original_inputs":context.config.origin_path},
        "native_identity":{"run_key":original.genesis().run_key(),
            "fingerprint":original.genesis().fingerprint().digest()?,
            "seed_at_us":original.genesis().seed_at().0, "sources":original.genesis().sources(),
            "original_seed":original.seed(), "original_auxiliary":original.auxiliary()},
        "checkpoint":{"ledger_physical_seq":pointer.seq, "chain_ordinal":checkpoint.chain.seq,
            "chain_head":checkpoint.chain.head, "file":checkpoint.state,
            "original_cut":recovery.read_checkpoint_cut(), "completed_cuts":recovery.checkpoint_cut_count()},
        "ledger_eof":{"physical_last_seq":ledger.last_seq, "chain_ordinal":ledger.chain.last_seq,
            "chain_head":ledger.chain.head, "chained_since_mark":ledger.chained_since_mark},
        "tape_eof":{"physical_range":recovery.verified_tape_range(), "prefix":recovery.verified_tape_prefix()},
        "recovered":{"completed_steps":recovery.completed_steps(), "last_committed_cut":recovery.last_cut(),
            "matched_suffix_rows":recovery.matched_suffix_rows(), "kill_epoch":recovery.kernel().state().authority.kill_epoch,
            "authority_mode":recovery.kernel().state().authority.mode,
            "checkpoint_pending_count":inputs.checkpoint_pending_count(), "consumed_pending_count":inputs.consumed_pending_count(),
            "applied_suffix_cuts":inputs.applied_cuts(), "quarantined_write_ahead_cuts":inputs.write_ahead_cuts(),
            "observed_ingest_seq_lower_bound":inputs.observed_sequence_lower_bound(),
            "awaiting_market_reconciliation":recovery.awaiting_market_reconciliation()},
        "resource_checks":build_resource_report(context),
    }))
}

fn build_resource_report(context: &ReportContext<'_, '_>) -> Value {
    let resources = &context.control.resources;
    json!({
        "trusted_policy":context.control.policy_path, "trusted_arch":context.control.arch_path,
        "trusted_budget_config":context.control.budget_path,
        "inventory_scope":"GLOBAL_INVENTORY_ONLY", "writer_zone_tier_admission":"NOT_ASSESSED",
        "inventory_verified_bytes":context.replica.total_bytes(), "inventory_byte_ceiling":context.bounds.zone.cap_bytes,
        "receipt_byte_ceiling":resources.max_snapshot_text_bytes, "receipt_file_count_ceiling":resources.max_snapshot_entries,
        "receipt_text_byte_ceiling":resources.max_snapshot_text_bytes, "inventory_one_file_byte_ceiling":context.bounds.max_file_bytes,
        "native_limits_scope":"ORIGINAL_PER_OWNER_AND_WIRE_FENCES",
        "checkpoint_file_byte_ceiling":context.config.max_checkpoint_file_bytes,
        "checkpoint_token_ceiling":context.config.max_checkpoint_tokens,
        "native_per_owner_entry_ceiling":context.config.max_snapshot_entries,
        "native_text_byte_ceiling":context.config.max_snapshot_text_bytes,
        "original_config_resources_within_independent_ceilings":true,
    })
}
