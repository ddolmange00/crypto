//! Replay source identity beyond the Tape: sealed datasets (including warm-up) and MMR terms.
//! These are replay inputs, not release/binary checksums; no release bundle enters the RunKey.
use std::collections::BTreeMap;

use crypto_campaign::feasibility::MmrTable;
use crypto_domain::fingerprint::SemanticFingerprint;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::symbol::Venue;
use crypto_store::lake::load_venue_manifest;

use super::kernel_run::KernelRunSpec;
use super::{ReplayError, compute_grid_closes};

pub fn hash_mmr_terms(table: &MmrTable) -> Result<Digest32, ReplayError> {
    let rows: Vec<_> = table
        .rows
        .iter()
        .map(|(symbol, row)| (symbol.code(), row.mmr.0, row.cum.0.to_string()))
        .collect();
    Ok(canonical_digest(
        "crypto.v3.MmrTerms.v1",
        &(
            &table.version,
            table.provenance,
            table.max_notional.0.to_string(),
            rows,
        ),
    )?)
}

pub fn bind_input_identity(
    fingerprint: &mut SemanticFingerprint,
    spec: &KernelRunSpec,
    mmr: &MmrTable,
) -> Result<(), ReplayError> {
    fingerprint.config_hashes.extend(build_source_hashes(spec)?);
    fingerprint
        .config_hashes
        .insert("mmr".to_string(), hash_mmr_terms(mmr)?);
    Ok(())
}

/// Capture before opening readers: an old reader must never acquire a newer source identity.
pub fn build_source_hashes(
    spec: &KernelRunSpec,
) -> Result<BTreeMap<String, Digest32>, ReplayError> {
    let primary = load_venue_manifest(&spec.lake_root, spec.venue)
        .map_err(crate::dump::DumpError::from)?
        .ok_or_else(|| ReplayError::Campaign("missing primary input manifest".to_string()))?;
    let mut datasets = BTreeMap::from([(
        crypto_store::lake::venue_name(spec.venue),
        Some(primary.manifest.seal.content_hash),
    )]);
    if spec.policies.context.liquidation {
        let venue = load_venue_manifest(&spec.lake_root, Venue::Hyperliquid)
            .map_err(crate::dump::DumpError::from)?;
        datasets.insert(
            "hyperliquid",
            venue.map(|loaded| loaded.manifest.seal.content_hash),
        );
    }
    let grid = spec
        .stfs
        .first()
        .copied()
        .unwrap_or(crypto_domain::time::Tf::H1);
    let first = compute_grid_closes(grid, spec.from_us, spec.to_us)?.0;
    let history: BTreeMap<_, _> = spec
        .symbols
        .iter()
        .map(|symbol| {
            Ok((
                symbol.code(),
                super::manifest::read_history_start(&spec.ledger, *symbol, first)?.0,
            ))
        })
        .collect::<Result<_, ReplayError>>()?;
    Ok(BTreeMap::from([
        (
            "registry_input".to_string(),
            crate::strategy_registry::bootstrap::RegistrySetup::load(&spec.registry_manifest, &spec.strategies_root)
                .and_then(|setup| setup.identity_hash()).map_err(|e| ReplayError::Campaign(e.to_string()))?,
        ),
        (
            "datasets".to_string(),
            canonical_digest("crypto.v3.ReplayDatasets.v1", &datasets)?,
        ),
        (
            "history".to_string(),
            canonical_digest("crypto.v3.ReplayHistory.v1", &history)?,
        ),
    ]))
}

pub fn validate_source_hashes(
    fingerprint: &SemanticFingerprint,
    captured: &BTreeMap<String, Digest32>,
) -> Result<(), ReplayError> {
    for (key, value) in captured {
        if fingerprint.config_hashes.get(key) != Some(value) {
            return Err(ReplayError::Campaign(format!(
                "replay source {key} changed while readers were loading"
            )));
        }
    }
    Ok(())
}
