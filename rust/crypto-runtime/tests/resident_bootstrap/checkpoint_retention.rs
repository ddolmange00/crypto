use super::*;
use crypto_runtime::live::recorder::resident::command::build_checkpoint_maintenance_plan;
use crypto_runtime::live::recorder::resident::command::{
    CheckpointCancelCommand, CheckpointRetireCommand, execute_approved_checkpoint_retirement,
    execute_checkpoint_retirement_cancellation,
};
use crypto_runtime::live::recorder::resident::config::ResidentConfig;
use crypto_runtime::live::recorder::resident::{OriginalAuxiliaryInputs, ResidentOrigin};
use crypto_store::checkpoint::{
    PACKED_CATALOG_FILE, pack_checkpoint, record_packed_checkpoint_verification, write_checkpoint,
};

#[test]
fn native_plan_preserves_ledger_sources_basis_aliases_and_grace() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let root = dir.path().canonicalize()?;
    let source = spec(&root)?;
    let config_path = root.join("resident.toml");
    let mut raw_config = checked_cold_fixture::fixture_config(&source);
    raw_config.storage_policy = "storage.toml".into();
    raw_config.architecture = "architecture.md".into();
    let repository = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let storage = std::fs::read_to_string(repository.join("config/v3/storage_policy.toml"))?
        .replace("data/runtime_v3/checkpoints/", "state/");
    std::fs::write(root.join("storage.toml"), storage)?;
    std::fs::copy(
        repository.join("ARCHITECTURE.md"),
        root.join("architecture.md"),
    )?;
    std::fs::create_dir_all(root.join("data/archive"))?;
    std::fs::write(&config_path, toml::to_string(&raw_config)?)?;
    let config = ResidentConfig::read(&config_path, &root)?;
    let prepared = PreparedResident::prepare(&source, seed()?, policy(), None)?;
    let genesis = prepared.genesis().clone();
    let seed_file = seed()?.publish_artifact(&source, &root, "owners", artifact_limits())?;
    let aux_file = OriginalAuxiliaryInputs::load(&source)?.publish_artifact(
        &source,
        &root,
        "owners",
        artifact_limits(),
    )?;
    genesis.publish(&config.genesis_path, 1 << 20)?;
    ResidentOrigin::create(genesis.clone(), seed_file, aux_file)?
        .publish(&config.origin_path, 1 << 20)?;
    let mut writer = open_ledger_writer(&config.ledger_path, genesis.run_key())?;
    let limits = artifact_limits();
    let files = (0..5)
        .map(|id| write_checkpoint(&root, "state", &vec![id; 1024], limits))
        .collect::<Result<Vec<_>, _>>()?;
    // Repeated pointers are legal. The same raw bytes must never be counted for removal twice.
    for (index, file) in [
        &files[0], &files[1], &files[1], &files[2], &files[3], &files[4],
    ]
    .into_iter()
    .enumerate()
    {
        writer.append_checkpoint(
            file.clone(),
            Ts(SYNTH_START + index as i64 * MINUTE),
            Watermark::W0,
        )?;
    }
    let now = (SYNTH_START + 6 * MINUTE) / 1000;
    assert!(build_checkpoint_maintenance_plan(&config_path, &root, now).is_err()); // writer owns lease
    drop(writer);
    let ledger = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default())?;
    let original_tail = ledger.verify()?;
    for (source, basis) in [(1, 0), (2, 0), (3, 2), (4, 0)] {
        let packed = pack_checkpoint(
            &root,
            &files[source],
            &files[basis],
            limits,
            1 << 20,
            1 << 20,
        )?;
        record_packed_checkpoint_verification(&root, "state", &packed, limits, 1 << 20, now)?;
    }
    let catalog_path = root.join("state").join(PACKED_CATALOG_FILE);
    let original_catalog = std::fs::read(&catalog_path)?;
    let before = build_checkpoint_maintenance_plan(&config_path, &root, now)?;
    // Exact pre-cancellation wire contract: existing approved digests must not change.
    assert!(before.previous_cancellation.is_none());
    assert!(
        serde_json::to_value(&before)?
            .get("previous_cancellation")
            .is_none()
    );
    let legacy_digest_input = serde_json::json!({
        "run_key": before.run_key, "ledger_seq": before.ledger_seq,
        "decision_hash": before.decision_hash, "policy": before.policy,
        "items": before.items, "immutable_inputs": before.immutable_inputs,
    });
    assert_eq!(
        before.plan_digest,
        crypto_domain::ids::Digest32(crypto_domain::canonical::tagged_hash(
            "crypto.v3.CheckpointMaintenancePlan.v1",
            &crypto_domain::canonical::encode_canonical(&legacy_digest_input)?
        ))
        .to_hex()
    );
    assert!(!before.removal_authorized);
    assert!(
        before
            .blockers
            .contains(&"CHECKPOINT_READER_GRACE_REQUIRED")
    );
    assert!(before.items.iter().all(|row| row.retained.recent));
    assert!(before.items[3].protected_basis); // packed source 3 requires direct file 2
    assert!(!before.items[3].redundant_raw_after_grace);
    assert!(before.items[5].current && before.items[5].retained.monthly_sor);
    assert!(!before.items[5].redundant_raw_after_grace); // even though the latest also has a copy
    assert_eq!(
        before.raw_bytes_after_grace,
        files[1].bytes + files[3].bytes
    );
    assert_eq!(before.raw_bytes_grace_elapsed, 0);
    let after = build_checkpoint_maintenance_plan(
        &config_path,
        &root,
        now + crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS,
    )?;
    assert_eq!(before.plan_digest, after.plan_digest);
    assert_eq!(
        after.blockers,
        ["EXPLICIT_ORIGINAL_REMOVAL_APPROVAL_REQUIRED"]
    );
    assert_eq!(after.raw_bytes_grace_elapsed, before.raw_bytes_after_grace);
    assert!(files.iter().all(|file| root.join(&file.path).exists()));
    assert_eq!(ledger.verify()?, original_tail);
    assert_eq!(std::fs::read(&catalog_path)?, original_catalog);
    let mut command = CheckpointRetireCommand {
        config_path: config_path.clone(),
        repo_root: root.clone(),
        approved_plan: crypto_domain::ids::Digest32::from_hex(&after.plan_digest)?,
    };
    struct Free(u64);
    impl crypto_store::retention::FreeSpaceProbe for Free {
        fn read_available_bytes(&self, _: &std::path::Path) -> std::io::Result<u64> {
            Ok(self.0)
        }
    }
    let due = now + crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS;
    assert!(execute_approved_checkpoint_retirement(&command, now, &Free(u64::MAX)).is_err());
    assert!(execute_approved_checkpoint_retirement(&command, due, &Free(0)).is_err());
    assert!(files.iter().all(|file| root.join(&file.path).exists()));
    assert!(!root.join("data/archive/retention_log.jsonl").exists());

    // A fixture models a crash after only the first preparation of the approved batch.
    // Native cancellation must preserve every original, authenticate the prefix, and require
    // a different approval even when files, ledger and the candidate set remain identical.
    let first = checkpoint_retirement_fixture::write_prepared_fixture(
        &root,
        &root.join("data/archive"),
        command.approved_plan,
        crypto_store::checkpoint::CheckpointRetirementBinding {
            run_key: genesis.run_key().0,
            ledger_seq: original_tail.last_seq,
            decision_hash: original_tail.chain.head,
        },
        after
            .items
            .iter()
            .filter(|item| item.redundant_raw_after_grace)
            .filter_map(|item| item.packed_receipt.clone())
            .map(|receipt| (receipt.original.path.clone(), receipt))
            .collect::<std::collections::BTreeMap<_, _>>()
            .into_values()
            .collect(),
        due,
    )?;
    let cancellation = CheckpointCancelCommand {
        config_path: config_path.clone(),
        repo_root: root.clone(),
        approved_plan: command.approved_plan,
        reason: "operator revoked unfinished fixture plan".into(),
    };
    let prepared_log = std::fs::read(root.join("data/archive/retention_log.jsonl"))?;
    let writer = open_ledger_writer(&config.ledger_path, genesis.run_key())?;
    assert!(
        execute_checkpoint_retirement_cancellation(&cancellation, due, &Free(u64::MAX)).is_err()
    );
    drop(writer);
    assert!(execute_checkpoint_retirement_cancellation(&cancellation, due, &Free(0)).is_err());
    assert_eq!(
        std::fs::read(root.join("data/archive/retention_log.jsonl"))?,
        prepared_log
    );
    let cancelled =
        execute_checkpoint_retirement_cancellation(&cancellation, due, &Free(u64::MAX))?;
    assert!(cancelled.cancelled);
    assert_eq!(cancelled.completed_sources, 0);
    assert_eq!(cancelled.files_unlinked_this_call, 0);
    assert!(!cancelled.native_p3_commit_verified);
    assert_eq!(
        cancelled.audit_cursor.line,
        first.next_cursor(Ts(due * 1000))?.line + 1
    );
    let revoked_log = std::fs::read(root.join("data/archive/retention_log.jsonl"))?;
    let repeated = execute_checkpoint_retirement_cancellation(&cancellation, due, &Free(0))?;
    assert_eq!(repeated.audit_cursor, cancelled.audit_cursor);
    assert_eq!(
        std::fs::read(root.join("data/archive/retention_log.jsonl"))?,
        revoked_log
    );
    assert_eq!(ledger.verify()?, original_tail);
    assert!(files.iter().all(|file| root.join(&file.path).exists()));
    assert!(execute_approved_checkpoint_retirement(&command, due, &Free(u64::MAX)).is_err());
    let replacement = build_checkpoint_maintenance_plan(&config_path, &root, due)?;
    assert_eq!(
        replacement.previous_cancellation,
        Some(cancelled.audit_cursor)
    );
    assert_ne!(replacement.plan_digest, after.plan_digest);
    assert_eq!(
        serde_json::to_value(&replacement.items)?,
        serde_json::to_value(&after.items)?
    );
    command.approved_plan = crypto_domain::ids::Digest32::from_hex(&replacement.plan_digest)?;
    let retired = execute_approved_checkpoint_retirement(&command, due, &Free(u64::MAX))?;
    assert_eq!(retired.completed_sources, 2);
    assert_eq!(retired.files_unlinked_this_call, 2);
    assert!(!retired.native_p3_commit_verified);
    for (index, file) in files.iter().enumerate() {
        assert_eq!(root.join(&file.path).exists(), ![1, 3].contains(&index));
        assert_eq!(
            crypto_store::checkpoint::read_checkpoint::<Vec<i32>>(&root, file, limits)?,
            vec![index as i32; 1024]
        );
    }
    let audit = std::fs::read(root.join("data/archive/retention_log.jsonl"))?;
    let retried = execute_approved_checkpoint_retirement(&command, due, &Free(u64::MAX))?;
    assert_eq!(retried.files_unlinked_this_call, 0);
    assert_eq!(
        std::fs::read(root.join("data/archive/retention_log.jsonl"))?,
        audit
    );
    assert_eq!(std::fs::read(&catalog_path)?, original_catalog);
    assert_eq!(ledger.verify()?, original_tail);
    // A later native run may extend the original ledger before maintenance is retried. The
    // approval still pins its immutable prefix, not the new tail, and grants no new source set.
    let mut writer = open_ledger_writer(&config.ledger_path, genesis.run_key())?;
    writer.append(
        &[crypto_store::ledger::TransitionRecord::from_payload(
            crypto_domain::transition::DurableTransitionKind::CapabilityDegraded,
            Ts(SYNTH_START + 7 * MINUTE),
            &serde_json::json!({"fixture_reason": "native ledger advanced after maintenance"}),
        )?],
        Watermark::W0,
    )?;
    writer.append_checkpoint(
        files[4].clone(),
        Ts(SYNTH_START + 8 * MINUTE),
        Watermark::W0,
    )?;
    drop(writer);
    let advanced_tail = ledger.verify()?;
    assert!(advanced_tail.last_seq > original_tail.last_seq);
    assert_ne!(advanced_tail.chain.head, original_tail.chain.head);
    let advanced = execute_approved_checkpoint_retirement(&command, due, &Free(u64::MAX))?;
    assert_eq!(advanced.files_unlinked_this_call, 0);
    assert_eq!(advanced.completed_sources, 2);
    assert_eq!(
        std::fs::read(root.join("data/archive/retention_log.jsonl"))?,
        audit
    );
    assert_eq!(ledger.verify()?, advanced_tail);

    // If a previously approved source becomes the current checkpoint, retry must refuse it.
    let mut writer = open_ledger_writer(&config.ledger_path, genesis.run_key())?;
    writer.append_checkpoint(
        files[1].clone(),
        Ts(SYNTH_START + 9 * MINUTE),
        Watermark::W0,
    )?;
    drop(writer);
    let protected_tail = ledger.verify()?;
    assert!(execute_approved_checkpoint_retirement(&command, due, &Free(u64::MAX)).is_err());
    assert_eq!(
        std::fs::read(root.join("data/archive/retention_log.jsonl"))?,
        audit
    );
    assert_eq!(ledger.verify()?, protected_tail);
    // An unregistered copy might have an unknown direct-basis dependency: refuse the whole plan.
    let unknown = root.join("state/unknown.cpipc.packed");
    std::fs::write(&unknown, b"unregistered fixture")?;
    assert!(build_checkpoint_maintenance_plan(&config_path, &root, now).is_err());
    std::fs::remove_file(unknown)?;
    // A valid original never conceals a corrupt copy during maintenance verification.
    let packed = root.join(format!("{}.packed", files[1].path));
    let mut corrupt = std::fs::read(&packed)?;
    corrupt[0] ^= 1;
    std::fs::write(packed, corrupt)?;
    assert!(build_checkpoint_maintenance_plan(&config_path, &root, now).is_err());
    assert_eq!(std::fs::read(catalog_path)?, original_catalog);
    assert_eq!(ledger.verify()?, protected_tail);
    Ok(())
}
