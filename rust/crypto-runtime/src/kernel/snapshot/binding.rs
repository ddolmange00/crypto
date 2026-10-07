//! Exact immutable source/config binding. Large contexts are hashed by their native owners in
//! bounded chunks; only the small policy/spec shape is assembled here.
use super::*;
use crate::replay::context::AuxContextSnapshotIdentity;
use crypto_domain::ids::canonical_digest;
use crypto_domain::snapshot::TrendContextSnapshot;

pub(crate) fn capture(
    config: &KernelConfig,
    lanes: &[SymbolLane<'_>],
) -> Result<KernelStateBinding, KernelError> {
    let injections: Vec<_> = config
        .injections
        .iter()
        .map(|(key, map)| {
            let zones: Vec<_> = map
                .zones
                .iter()
                .map(|z| (z.level_id, z.lo, z.hi, z.grade, z.blocking))
                .collect();
            (
                key,
                zones,
                map.trend.as_ref().map(TrendContextSnapshot::capture),
            )
        })
        .collect();
    let mmr: Vec<_> = config
        .mmr
        .rows
        .iter()
        .map(|(symbol, row)| (symbol, row.mmr, row.cum))
        .collect();
    // As in replay/kernel_identity::format_policy_delta, policies lacking serde use their
    // complete derived Debug fields. This representation is tied to the exact engine schema;
    // it contains fixed-point policy values, not rounded observed statistics.
    let policies = format!("{:?}", config.policies);
    let config_digest = canonical_digest(
        "crypto.v3.KernelCheckpointConfig.v1",
        &(
            (
                crate::replay::kernel_run::KERNEL_ENGINE_VERSION,
                config.run_key,
                config.config_hash,
            ),
            (
                config.venue,
                &config.stfs,
                config.tick,
                config.trend_bars,
                config.genesis_at,
            ),
            policies,
            config.specs.iter().collect::<Vec<_>>(),
            (
                &config.mmr.version,
                config.mmr.provenance,
                config.mmr.max_notional,
                mmr,
            ),
            config.recipes.iter().collect::<Vec<_>>(),
            &config.faults.reducer_panics,
            injections,
            config
                .package_registry
                .capture_owner_snapshot(Ts(i64::MAX))
                .map_err(|e| refuse(e.to_string()))?
                .binding_hash,
        ),
    )?;
    let contexts = AuxContextSnapshotIdentity::capture(
        &config.macro_ctx,
        &config.text_ctx,
        &config.options_ctx,
        &config.cross_venue_ctx,
    )?;
    let symbols = lanes
        .iter()
        .map(|lane| Ok((lane.symbol(), lane.driver.immutable_snapshot_binding()?)))
        .collect::<Result<Vec<_>, KernelError>>()?;
    Ok(KernelStateBinding {
        config_digest,
        contexts,
        symbols,
    })
}
