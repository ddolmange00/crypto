//! Original execution policies and package pins; no chart/history seed is loaded.
use super::*;
use crate::live::recorder::resident::{OriginalAuxiliaryInputs, ResidentOrigin};
use crate::replay::context::AuxContextSnapshotIdentity;
use crypto_domain::ids::canonical_digest;
use std::collections::BTreeMap;

pub(super) fn read_position_config(
    config: &ResidentConfig,
    original: &ResidentOrigin,
    control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Result<crate::kernel::KernelConfig, LiveError> {
    let mut spec = config.spec();
    let limits = config.checkpoint_limits();
    let auxiliary = OriginalAuxiliaryInputs::read_artifact_selected(
        &mut spec,
        &config.checkpoint_root,
        original.auxiliary(),
        original.genesis(),
        limits.artifact,
        limits.live,
        control,
    )
    .map_err(fail)?;
    let fp = original.genesis().fingerprint();
    let hashes: BTreeMap<_, _> = ["resident_seed", "registry_input"]
        .into_iter()
        .map(|key| {
            fp.config_hashes
                .get(key)
                .copied()
                .map(|hash| (key.to_owned(), hash))
                .ok_or_else(|| fail("position config original source identity missing"))
        })
        .collect::<Result<_, _>>()?;
    let policy_hash = canonical_digest(
        "crypto.v3.ResidentPolicy.v1",
        &(
            format!("{:?}", config.policy()),
            format!("{:?}", spec.policies),
        ),
    )
    .map_err(fail)?;
    let (kernel, _) = crate::replay::kernel_run::assemble_kernel_config_with_original(
        &spec,
        hashes,
        Some(auxiliary),
        |fp, loaded| {
            let aux = AuxContextSnapshotIdentity::capture(
                loaded.macro_ctx,
                loaded.text_ctx,
                loaded.options_ctx,
                loaded.cross_venue_ctx,
            )?;
            fp.config_hashes.insert(
                "resident_aux".into(),
                canonical_digest("crypto.v3.ResidentAux.v1", &aux)?,
            );
            fp.config_hashes
                .insert("resident_policy".into(), policy_hash);
            let mut mask = crate::replay::kernel_identity::build_capability_mask(&spec);
            mask.retain(|(name, _)| name != "BOOK");
            mask.push(("BOOK".into(), "PUBLIC_SNAPSHOT_DIFF_OBSERVED".into()));
            mask.push((
                "MARK".into(),
                "PUBLIC_OBSERVED_S1_S2_S3_OR_NATIVE_S4".into(),
            ));
            fp.capability_mask_hash =
                canonical_digest("crypto.v3.ResidentCapabilityTier.v1", &mask)?;
            fp.latency_model_version = "resident.receipt_dequeue.v1".into();
            let actual = ResidentGenesis::capture(
                Ts(spec.from_us),
                spec.venue,
                original.genesis().sources().to_vec(),
                fp.clone(),
            )?;
            original.genesis().validate_match(&actual)?;
            Ok(actual.run_key())
        },
    )
    .map_err(fail)?;
    Ok(kernel)
}
