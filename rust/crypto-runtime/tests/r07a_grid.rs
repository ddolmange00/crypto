//! R07-a pre-registered grid (PLAN C90-03 · T135; STRATEGY §12 PARAM-00 "R07-a 사전 등록 목록
//! 38"; §10 EVID-00 튜닝 규약): the 38 rows build through the owners' validators, row 1 is the
//! baseline (config hash and kernel policies), every row has its own config hash, rows outside
//! the registry are refused, the PENDING rows are exactly the two whose consumer is a
//! `PendingSwitches` field, and the registry still hashes to the frozen file
//! `config/v3/r07a_grid.v1.json` (a changed row after results = this test fails = a new
//! registration). `CRYPTO_GRID_FREEZE_WRITE=1` rewrites the file from the registry (the
//! registration step; never after a grid result was read).
use std::collections::BTreeSet;
use std::path::PathBuf;

use crypto_runtime::config::ablation::grid::{
    GRID_FREEZE_PATH, GRID_REGISTERED_AT, GridFreeze, R07A_GRID, build_grid_config, describe_grid,
    describe_hypotheses,
};
use crypto_runtime::config::ablation::hypothesis::{HYPOTHESES, HYPOTHESES_FREEZE_PATH};
use crypto_runtime::config::ablation::{AblationError, ArmConfig};
use crypto_runtime::config::check::compute_arm_config_hash;
use crypto_runtime::kernel::KernelPolicies;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

#[test]
fn the_38_rows_validate_row_1_is_the_baseline_and_every_row_has_its_own_hash() -> Fallible<()> {
    let rows: Vec<u8> = R07A_GRID.iter().map(|row| row.row).collect();
    assert_eq!(rows, (1..=38).collect::<Vec<u8>>(), "the canon table order");
    let baseline = ArmConfig::baseline()?;
    let baseline_hash = compute_arm_config_hash(&baseline)?;
    let mut hashes = BTreeSet::new();
    for grid in &R07A_GRID {
        let config = build_grid_config(grid.row)?;
        let hash = compute_arm_config_hash(&config)?;
        assert!(
            hashes.insert(hash),
            "row {}: distinct config hash",
            grid.row
        );
        if grid.row == 1 {
            assert!(grid.delta.is_empty());
            assert_eq!(hash, baseline_hash, "row 1 = the §12 baseline");
            assert_eq!(config.policies, baseline.policies);
            let kernel = format!("{:?}", config.policies.into_kernel_policies());
            assert_eq!(kernel, format!("{:?}", KernelPolicies::v3_initial()));
        } else {
            assert!(!grid.delta.is_empty(), "row {}", grid.row);
            assert_ne!(config.policies, baseline.policies, "row {}", grid.row);
        }
    }
    let pending: BTreeSet<u8> = R07A_GRID
        .iter()
        .filter(|row| row.pending.is_some())
        .map(|row| row.row)
        .collect();
    assert_eq!(
        pending,
        BTreeSet::from([9, 21]),
        "⑦ 하위 TF 트레일 · ⑩ RETEST_HOLD"
    );
    for row in [0u8, 39, 255] {
        assert!(
            matches!(build_grid_config(row), Err(AblationError::GridRow(r)) if r == row),
            "row {row} refused (T135)"
        );
    }
    Ok(())
}

#[test]
fn the_registry_hashes_to_the_frozen_grid_file() -> Fallible<()> {
    let computed = describe_grid()?;
    assert_eq!(computed.rows.len(), 38);
    assert_eq!(computed.registered_at, GRID_REGISTERED_AT);
    let path = repo_root().join(GRID_FREEZE_PATH);
    let text = format!("{}\n", serde_json::to_string_pretty(&computed)?);
    if std::env::var("CRYPTO_GRID_FREEZE_WRITE").as_deref() == Ok("1") {
        std::fs::write(&path, &text)?;
    }
    let frozen: GridFreeze = serde_json::from_str(&std::fs::read_to_string(&path)?)?;
    for (computed, frozen) in computed.rows.iter().zip(&frozen.rows) {
        assert_eq!(
            computed, frozen,
            "row {}: the registry changed after registration (EVID-00: register anew)",
            computed.row
        );
    }
    assert_eq!(computed, frozen);
    Ok(())
}

/// Hypothesis rows 101+ (`config::ablation::hypothesis`): each builds, differs from the baseline
/// and from every R07-a row, and the registry hashes to `config/v3/hypotheses.v1.json`
/// (`CRYPTO_GRID_FREEZE_WRITE=1` writes it at registration, before any result of the rows).
#[test]
fn hypothesis_rows_are_distinct_and_hash_to_their_frozen_file() -> Fallible<()> {
    let baseline_hash = compute_arm_config_hash(&ArmConfig::baseline()?)?;
    let mut hashes = BTreeSet::new();
    for row in &R07A_GRID {
        hashes.insert(compute_arm_config_hash(&build_grid_config(row.row)?)?);
    }
    for row in &HYPOTHESES {
        assert!(row.row > 100, "hypothesis rows are numbered from 101");
        let hash = compute_arm_config_hash(&build_grid_config(row.row)?)?;
        assert_ne!(hash, baseline_hash, "row {}", row.row);
        assert!(hashes.insert(hash), "row {}: distinct config hash", row.row);
    }
    let computed = describe_hypotheses()?;
    let path = repo_root().join(HYPOTHESES_FREEZE_PATH);
    let text = format!("{}
", serde_json::to_string_pretty(&computed)?);
    if std::env::var("CRYPTO_GRID_FREEZE_WRITE").as_deref() == Ok("1") {
        std::fs::write(&path, &text)?;
    }
    let frozen: GridFreeze = serde_json::from_str(&std::fs::read_to_string(&path)?)?;
    assert_eq!(computed, frozen, "the hypothesis registry changed after registration");
    Ok(())
}
