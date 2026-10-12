//! Permanent original global inputs and compiled catalog membership. Typed Arrow/ZSTD owns
//! physical rows; genesis owns semantic authenticity. Neither an opaque DTO nor current
//! provider files can supply recovery authority.
use super::{ResidentGenesis, refuse};
use crate::recipe_cli::{RecipeCatalogCapture, RecipeCatalogSnapshot};
pub use crate::replay::kernel_run::OriginalAuxiliaryInputs;
use crate::replay::{
    ReplayError,
    context::{self, AuxContextSnapshotIdentity},
    kernel_run::KernelRunSpec,
};
use crate::strategy_registry::bootstrap::{RegistrySetupCapture, RegistrySetupSnapshot};
use crypto_campaign::feasibility::{MmrRow, MmrTable};
use crypto_domain::{
    envelope::Provenance,
    ids::canonical_digest,
    num::{Money, Rate, Ts},
    snapshot::SnapshotLimits,
    symbol::{CORE_SYMBOLS, Symbol, Venue},
};
use crypto_store::{
    checkpoint::{
        CheckpointLimits, CheckpointReadControl, read_checkpoint_controlled, write_checkpoint,
    },
    ledger::CheckpointFile,
};
use serde::{Deserialize, Serialize};
use std::{collections::BTreeMap, path::Path};

const SCHEMA: &str = "crypto.v3.ResidentOriginalAuxiliary.v1";

#[cfg(test)]
mod tests;

#[derive(Serialize)]
struct Capture<'a> {
    schema: &'static str,
    seed_at: Ts,
    venue: Venue,
    binding: AuxContextSnapshotIdentity,
    contexts: context::original::ContextCapture<'a>,
    mmr: CaptureMmr<'a>,
    recipes: RecipeCatalogCapture<'a>,
    registry: RegistrySetupCapture<'a>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Snapshot {
    schema: String,
    seed_at: Ts,
    venue: Venue,
    binding: AuxContextSnapshotIdentity,
    contexts: context::original::Snapshot,
    mmr: SnapshotMmr,
    recipes: RecipeCatalogSnapshot,
    registry: RegistrySetupSnapshot,
}
#[derive(Serialize)]
struct CaptureMmr<'a> {
    version: &'a str,
    provenance: Provenance,
    max_notional: i128,
    rows: Vec<(Symbol, Rate, i128)>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SnapshotMmr {
    version: String,
    provenance: Provenance,
    max_notional: i128,
    rows: Vec<(Symbol, Rate, i128)>,
}

impl OriginalAuxiliaryInputs {
    fn binding(&self) -> Result<AuxContextSnapshotIdentity, ReplayError> {
        Ok(AuxContextSnapshotIdentity::capture(
            &self.macro_ctx,
            &self.text_ctx,
            &self.options_ctx,
            &self.cross_venue_ctx,
        )?)
    }

    /// Publish before construction consumes these same owners. The caller owns storage
    /// preflight, retention and durable pointer publication beside the original seed/genesis.
    pub fn publish_artifact(
        &self,
        spec: &KernelRunSpec,
        root: &Path,
        relative_dir: &str,
        limits: CheckpointLimits,
    ) -> Result<CheckpointFile, ReplayError> {
        super::seed::validate_spec(spec)?;
        limits.validate().map_err(refuse)?;
        let capture = Capture {
            schema: SCHEMA,
            seed_at: Ts(spec.from_us),
            venue: spec.venue,
            binding: self.binding()?,
            contexts: context::original::ContextCapture::capture(
                &self.macro_ctx,
                &self.text_ctx,
                &self.options_ctx,
                &self.cross_venue_ctx,
            ),
            mmr: CaptureMmr {
                version: &self.mmr.version,
                provenance: self.mmr.provenance,
                max_notional: self.mmr.max_notional.0,
                rows: self
                    .mmr
                    .rows
                    .iter()
                    .map(|(s, r)| (*s, r.mmr, r.cum.0))
                    .collect(),
            },
            recipes: self.recipes.capture(),
            registry: self.setup.capture(),
        };
        write_checkpoint(root, relative_dir, &capture, limits).map_err(refuse)
    }

    /// No provider/package/manifest path is opened. Token and text budgets conservatively
    /// bound every nested native entry before allocation and before executable-body validation.
    pub fn read_artifact(
        spec: &KernelRunSpec,
        root: &Path,
        pointer: &CheckpointFile,
        genesis: &ResidentGenesis,
        codec_limits: CheckpointLimits,
        owner_limits: SnapshotLimits,
    ) -> Result<Self, ReplayError> {
        Self::read_artifact_checked(
            &mut spec.clone(),
            root,
            pointer,
            genesis,
            codec_limits,
            owner_limits,
            false,
            &CheckpointReadControl::default(),
        )
    }

    /// Recover provider selection and the run's sTF lanes from the authenticated original
    /// registry, never today's files.
    pub(crate) fn read_artifact_selected(
        spec: &mut KernelRunSpec,
        root: &Path,
        pointer: &CheckpointFile,
        genesis: &ResidentGenesis,
        codec_limits: CheckpointLimits,
        owner_limits: SnapshotLimits,
        control: &CheckpointReadControl,
    ) -> Result<Self, ReplayError> {
        Self::read_artifact_checked(
            spec,
            root,
            pointer,
            genesis,
            codec_limits,
            owner_limits,
            true,
            control,
        )
    }

    #[allow(clippy::too_many_arguments)] // Original identity/budgets plus a read-only stop probe.
    fn read_artifact_checked(
        spec: &mut KernelRunSpec,
        root: &Path,
        pointer: &CheckpointFile,
        genesis: &ResidentGenesis,
        mut codec_limits: CheckpointLimits,
        owner_limits: SnapshotLimits,
        select_context: bool,
        control: &CheckpointReadControl,
    ) -> Result<Self, ReplayError> {
        control.check().map_err(refuse)?;
        super::seed::validate_spec(spec)?;
        genesis.validate_match(genesis)?;
        if owner_limits.max_entries == 0 || owner_limits.max_string_bytes == 0 {
            return Err(refuse("zero original auxiliary owner budget"));
        }
        codec_limits.max_tokens = codec_limits
            .max_tokens
            .min(u64::try_from(owner_limits.max_entries).map_err(refuse)?);
        codec_limits.max_text_bytes = codec_limits
            .max_text_bytes
            .min(u64::try_from(owner_limits.max_string_bytes).map_err(refuse)?);
        codec_limits.max_scalar_bytes = codec_limits
            .max_scalar_bytes
            .min(owner_limits.max_string_bytes);
        codec_limits.frame_rows = codec_limits
            .frame_rows
            .min(usize::try_from(codec_limits.max_tokens).unwrap_or(usize::MAX));
        let saved: Snapshot =
            read_checkpoint_controlled(root, pointer, codec_limits, control).map_err(refuse)?;
        if saved.schema != SCHEMA
            || saved.seed_at != Ts(spec.from_us)
            || saved.seed_at != genesis.seed_at()
            || saved.venue != spec.venue
            || genesis.fingerprint().config_hashes.get("resident_aux")
                != Some(&canonical_digest(
                    "crypto.v3.ResidentAux.v1",
                    &saved.binding,
                )?)
        {
            return Err(refuse(
                "original auxiliary artifact schema/cut/binding differs",
            ));
        }
        let setup = saved.registry.restore().map_err(refuse)?;
        control.check().map_err(refuse)?;
        if select_context {
            context::data_axes::DataAxisSwitches::from_providers(
                setup.read_selected_context_providers().map_err(refuse)?,
            )
            .apply(&mut spec.policies.context);
            // The run's lanes come from the same authenticated original registry (D-50: an
            // active binding's `scenario_tfs` adds its sTF; a 1H · 4H registry changes nothing).
            spec.stfs = setup.compute_run_stfs(&spec.stfs);
        }
        let (macro_ctx, text_ctx, options_ctx, cross_venue_ctx) = saved.contexts.restore(
            spec.policies.context,
            (Ts(spec.from_us), Ts(spec.to_us)),
            &spec.symbols,
        )?;
        let original = Self {
            macro_ctx,
            text_ctx,
            options_ctx,
            cross_venue_ctx,
            mmr: saved.mmr.restore()?,
            recipes: saved.recipes.restore().map_err(refuse)?,
            setup,
        };
        control.check().map_err(refuse)?;
        if original.binding()? != saved.binding
            || genesis.fingerprint().config_hashes.get("mmr")
                != Some(&crate::replay::kernel_input_identity::hash_mmr_terms(
                    &original.mmr,
                )?)
            || genesis.fingerprint().config_hashes.get("registry_input")
                != Some(&original.registry_identity()?)
            || original.recipes.build_catalog().map_err(refuse)?.1
                != genesis.fingerprint().recipe_set_hash
        {
            return Err(refuse(
                "actual original auxiliary owners differ from genesis",
            ));
        }
        // Cached source commitments and current rule sections are separately native fingerprint
        // inputs. Rebuild them from restored owners; never trust an artifact's declared digests.
        let actual = crate::replay::kernel_identity::build_fingerprint(
            spec,
            genesis.fingerprint().recipe_set_hash,
            &original.macro_ctx.identity(),
            &original.text_ctx,
            &original.options_ctx.identity(),
            &original.cross_venue_ctx.identity(),
        )?;
        if actual.engine_version != genesis.fingerprint().engine_version {
            return Err(refuse("original auxiliary engine version differs"));
        }
        for (name, digest) in actual.config_hashes {
            if genesis.fingerprint().config_hashes.get(&name) != Some(&digest) {
                return Err(refuse(format!(
                    "original auxiliary fingerprint section differs: {name}"
                )));
            }
        }
        Ok(original)
    }
}
impl SnapshotMmr {
    fn restore(self) -> Result<MmrTable, ReplayError> {
        let mut rows = BTreeMap::new();
        for (symbol, mmr, cum) in self.rows {
            if !(0..crypto_domain::num::E8).contains(&mmr.0)
                || cum < 0
                || rows
                    .insert(
                        symbol,
                        MmrRow {
                            mmr,
                            cum: Money(cum),
                        },
                    )
                    .is_some()
            {
                return Err(refuse("original MMR row/range/membership"));
            }
        }
        if self.version != "mmr_table.v1"
            || self.max_notional <= 0
            || rows.keys().copied().collect::<Vec<_>>() != CORE_SYMBOLS
        {
            return Err(refuse("original MMR version/budget/membership"));
        }
        Ok(MmrTable {
            version: self.version,
            provenance: self.provenance,
            max_notional: Money(self.max_notional),
            rows,
        })
    }
}
