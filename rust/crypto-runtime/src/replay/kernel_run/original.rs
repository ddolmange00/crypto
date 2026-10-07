//! Exact native loaded input owners, shared by replay and resident configuration assembly.
use super::{KernelRunSpec, refuse};
use crate::{
    recipe_cli::{OriginalRecipeCatalog, load_original_recipe_catalog},
    replay::{
        ReplayError,
        context::{self, CrossVenueContext, MacroContext, OptionsContext, TextContext},
    },
    strategy_registry::bootstrap::RegistrySetup,
};
use crypto_campaign::feasibility::MmrTable;
use crypto_domain::ids::Digest32;

/// Load once or recover through the resident artifact. Fields cannot be externally replaced.
pub struct OriginalAuxiliaryInputs {
    pub(crate) macro_ctx: MacroContext,
    pub(crate) text_ctx: TextContext,
    pub(crate) options_ctx: OptionsContext,
    pub(crate) cross_venue_ctx: CrossVenueContext,
    pub(crate) mmr: MmrTable,
    pub(crate) recipes: OriginalRecipeCatalog,
    pub(crate) setup: RegistrySetup,
}
impl OriginalAuxiliaryInputs {
    pub fn load(spec: &KernelRunSpec) -> Result<Self, ReplayError> {
        let setup = RegistrySetup::load(&spec.registry_manifest, &spec.strategies_root).map_err(refuse)?;
        Self::load_with_registry(spec, setup)
    }

    /// The caller selected context switches from this same immutable registry owner.
    pub(crate) fn load_with_registry(spec: &KernelRunSpec, setup: RegistrySetup) -> Result<Self, ReplayError> {
        let recipes = load_original_recipe_catalog(&spec.strategies_root).map_err(refuse)?;
        let macro_ctx = MacroContext::load_for_symbols(
            &spec.lake_root,
            spec.policies.context,
            (spec.from_us, spec.to_us),
            &spec.symbols,
        )?;
        let text_ctx = TextContext::load(
            &context::text_ctx::outbox_dir(&spec.lake_root),
            spec.policies.context,
            spec.to_us,
        )?;
        let options_ctx = OptionsContext::load(&spec.lake_root, spec.policies.context, spec.to_us)?;
        let cross_venue_ctx = CrossVenueContext::load_for_symbols(
            &spec.lake_root,
            spec.policies.context,
            spec.to_us,
            &spec.symbols,
        )?;
        let text = std::fs::read_to_string(&spec.mmr_table).map_err(|source| ReplayError::Io {
            path: spec.mmr_table.clone(),
            source,
        })?;
        let mmr = crypto_campaign::feasibility::parse_mmr_table(&text).map_err(refuse)?;
        Ok(Self {
            macro_ctx,
            text_ctx,
            options_ctx,
            cross_venue_ctx,
            mmr,
            recipes,
            setup,
        })
    }
    pub fn registry_identity(&self) -> Result<Digest32, ReplayError> {
        self.setup.identity_hash().map_err(refuse)
    }
}
