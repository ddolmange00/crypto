//! Fixed original seed and genesis for the existing owned Kernel. No IO loop starts here.
//! Replay keeps its finite-Tape identity; a resident run binds its immutable input namespace
//! before any future public observation exists. Exact future cuts remain bound by Tape prefixes.
pub mod aux_seed;
mod checkpoint_budget;
pub mod cold_recovery;
pub mod command;
pub mod config;
mod identity;
pub(in crate::live::recorder) mod minute_admission;
mod origin;
mod readiness;
mod seed;
pub mod services;
pub use aux_seed::OriginalAuxiliaryInputs;
pub use identity::{ResidentGenesis, ResidentSourceIdentity};
pub use origin::ResidentOrigin;
pub use readiness::ResidentSeedReadiness;
pub use seed::ResidentSeed;

use crypto_domain::fingerprint::SemanticFingerprint;
use crypto_domain::ids::canonical_digest;
use crypto_domain::num::Ts;
use crypto_map::producers::StreamLimits;
use crypto_store::ledger::LedgerReader;
use std::collections::BTreeMap;

use super::RecorderPolicy;
use super::inputs::{DecisionInputPolicy, DecisionInputs};
use crate::kernel::{Kernel, KernelConfig, OwnedSymbolSource};
use crate::live::policy::LivePolicy;
use crate::recovery::full_state::{
    CheckpointRecovery, FullRecovered, recover_owned_kernel_from_checkpoint,
    recover_owned_kernel_from_checkpoint_with_companion,
};
use crate::replay::ReplayError;
use crate::replay::context::{AuxContextSnapshotIdentity, ContextSeries};
use crate::replay::kernel_run::{KernelRunSpec, assemble_kernel_config_with_original};
use crate::strategy_registry::bootstrap::RegistrySetup;

/// Caller-declared resident budgets and actual recorder policies; no production defaults inferred
/// from test fixture sizes. These policies participate in the fixed genesis identity.
#[derive(Debug, Clone)]
pub struct ResidentPolicy {
    pub stream: StreamLimits,
    pub inputs: DecisionInputPolicy,
    pub live: LivePolicy,
    pub recorder: RecorderPolicy,
}

impl ResidentPolicy {
    fn validate(&self, seed: Ts) -> Result<(), ReplayError> {
        self.live.validate().map_err(refuse)?;
        DecisionInputs::new(seed, self.inputs).map_err(refuse)?;
        if self.stream.max_bars_per_tf == 0
            || self.stream.max_zones == 0
            || self.stream.max_revisions == 0
            || self.stream.max_live_members == 0
            || self.inputs.official_mark_window != self.recorder.mark_official_window
            || self.inputs.mark_close_grace != self.recorder.rollup_close_grace
        {
            return Err(refuse("resident budgets/recorder decision policy differ"));
        }
        Ok(())
    }
}

/// Loaded config and original owners. Fields stay private after their hashes are sealed.
/// Taking the owned books is one-shot. A recovered Kernel is not yet a resumed recorder session.
pub struct PreparedResident {
    config: KernelConfig,
    genesis: ResidentGenesis,
    contexts: BTreeMap<crypto_domain::symbol::Symbol, ContextSeries>,
    books: Option<BTreeMap<crypto_domain::symbol::Symbol, crate::dump::book::BarBook>>,
    policy: ResidentPolicy,
}

fn refuse(error: impl std::fmt::Display) -> ReplayError {
    ReplayError::Campaign(format!("resident bootstrap: {error}"))
}

impl PreparedResident {
    /// spec.from_us == spec.to_us is the original M1 seed cut, never a future replay horizon.
    /// Supply the persisted genesis on reopen; reloading changed original sources then refuses.
    pub fn prepare(
        spec: &KernelRunSpec,
        seed: ResidentSeed,
        policy: ResidentPolicy,
        pinned: Option<&ResidentGenesis>,
    ) -> Result<Self, ReplayError> {
        Self::prepare_with_original(spec, seed, policy, pinned, None)
    }

    /// Original auxiliary owners avoid reloading mutable sources during cold assembly.
    pub fn prepare_with_original(
        spec: &KernelRunSpec,
        mut seed: ResidentSeed,
        policy: ResidentPolicy,
        pinned: Option<&ResidentGenesis>,
        original: Option<OriginalAuxiliaryInputs>,
    ) -> Result<Self, ReplayError> {
        seed::validate_spec(spec)?;
        policy.validate(Ts(spec.from_us))?;
        let sources = seed.identify(spec)?;
        let source_hashes = BTreeMap::from([
            (
                "resident_seed".into(),
                canonical_digest("crypto.v3.ResidentSeed.v1", &sources)?,
            ),
            (
                "registry_input".into(),
                match &original {
                    Some(inputs) => inputs.registry_identity()?,
                    None => RegistrySetup::load(&spec.registry_manifest, &spec.strategies_root)
                        .and_then(|setup| setup.identity_hash())
                        .map_err(refuse)?,
                },
            ),
        ]);
        // Debug is complete derived policy text, pinned to this engine/schema, as for existing
        // checkpoint config binding. Never encode observed floating statistics through Debug.
        let policy_hash = canonical_digest(
            "crypto.v3.ResidentPolicy.v1",
            &(format!("{policy:?}"), format!("{:?}", spec.policies)),
        )?;
        let mut descriptor = None;
        let (config, _): (_, SemanticFingerprint) =
            assemble_kernel_config_with_original(spec, source_hashes, original, |fp, loaded| {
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
                // A declared supported source tier is not a READY observation. The existing census
                // and per-cut capability events still determine whether risk may increase.
                let mut mask = crate::replay::kernel_identity::build_capability_mask(spec);
                mask.retain(|(name, _)| name != "BOOK");
                mask.push(("BOOK".into(), "PUBLIC_SNAPSHOT_DIFF_OBSERVED".into()));
                mask.push((
                    "MARK".into(),
                    "PUBLIC_OBSERVED_S1_S2_S3_OR_NATIVE_S4".into(),
                ));
                fp.capability_mask_hash =
                    canonical_digest("crypto.v3.ResidentCapabilityTier.v1", &mask)?;
                fp.latency_model_version = "resident.receipt_dequeue.v1".into();
                let genesis =
                    ResidentGenesis::capture(Ts(spec.from_us), spec.venue, sources, fp.clone())?;
                if let Some(expected) = pinned {
                    expected.validate_match(&genesis)?;
                }
                let run_key = genesis.run_key();
                descriptor = Some(genesis);
                Ok(run_key)
            })?;
        Ok(Self {
            config,
            genesis: descriptor.ok_or_else(|| refuse("missing derived genesis"))?,
            contexts: seed.contexts,
            books: Some(seed.books),
            policy,
        })
    }

    pub fn config(&self) -> &KernelConfig {
        &self.config
    }

    /// Authenticate the analysis checkpoint independently of the newer economic owner.
    /// Overlaying positions must succeed before attaching the single original writer.
    #[allow(clippy::type_complexity)]
    pub(in crate::live::recorder) fn restore_analysis_with_positions(
        &mut self,
        reader: &LedgerReader,
        root: &std::path::Path,
        seq: u64,
        limits: super::checkpoint::RecorderCheckpointLimits,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<
        (
            Kernel<'_>,
            super::core::RecorderCore,
            DecisionInputs,
            u64,
            Option<crate::decision_tape::DecisionTapePosition>,
        ),
        ReplayError,
    > {
        let loaded = crate::kernel::snapshot::artifact::read_kernel_checkpoint_with_companion_bounded_controlled::<super::checkpoint::RecorderCompanion>(
            root, reader, seq, self.config.run_key, limits.artifact, limits.kernel.owner, control,
        ).map_err(refuse)?;
        let (checkpoint, companion) = loaded.into_parts();
        let saved_steps = checkpoint.completed_steps();
        let saved_cut = checkpoint.last_cut().cloned();
        let (core, session, _) = super::checkpoint::prepare_owners(
            &checkpoint,
            companion,
            self.genesis.seed_at(),
            &self.policy,
            limits.live,
        )
        .map_err(refuse)?;
        let mut inputs = session.into_checkpoint_inputs();
        let (config, sources) = self.take_sources()?;
        let mut kernel = Kernel::restore_captured_owned_state_controlled(
            config,
            sources,
            checkpoint.into_captured(),
            reader,
            seq,
            limits.kernel,
            control,
        )
        .map_err(refuse)?;
        if !kernel
            .restore_current_positions(reader, root, limits.artifact)
            .map_err(refuse)?
        {
            return Err(refuse(
                "current position owner disappeared before analysis attachment",
            ));
        }
        inputs
            .reconcile_confirmed_retention(
                reader,
                kernel.state().retention_audit,
                kernel
                    .state()
                    .last_decision_at
                    .unwrap_or(kernel.genesis_at()),
            )
            .map_err(refuse)?;
        Ok((kernel, core, inputs, saved_steps, saved_cut))
    }
    pub fn genesis(&self) -> &ResidentGenesis {
        &self.genesis
    }
    pub fn policy(&self) -> &ResidentPolicy {
        &self.policy
    }

    /// Fresh means an actually empty, verified ledger with this exact genesis. A nonempty ledger
    /// must use full recovery; this never silently replaces it with a new in-memory owner.
    /// The returned Kernel is sinkless and starts with the native KILL_ENTRIES authority.
    pub fn create_fresh_kernel(
        &mut self,
        ledger: &LedgerReader,
    ) -> Result<Kernel<'_>, ReplayError> {
        self.genesis.validate_ledger(ledger)?;
        if ledger.verify().map_err(refuse)?.last_seq != 0 {
            return Err(refuse("nonempty resident ledger requires recovery"));
        }
        let (config, sources) = self.take_sources()?;
        Kernel::create_owned(config, sources, None).map_err(refuse)
    }

    /// Authentication uses the original descriptor, seed, physical checkpoint and exact Tape.
    /// FullRecovered's later WAL cuts still require recorder/session reconciliation before live IO.
    pub fn recover_kernel(
        &mut self,
        input: &CheckpointRecovery<'_>,
    ) -> Result<FullRecovered<'_>, ReplayError> {
        self.genesis.validate_ledger(input.ledger)?;
        let (config, sources) = self.take_sources()?;
        recover_owned_kernel_from_checkpoint(config, sources, input).map_err(refuse)
    }

    /// Recover kernel suffix and return the same artifact's original checkpoint companion.
    /// Companion owners still need reconciliation before resident transport can resume.
    pub fn recover_kernel_with_companion<C: serde::de::DeserializeOwned>(
        &mut self,
        input: &CheckpointRecovery<'_>,
    ) -> Result<(FullRecovered<'_>, C), ReplayError> {
        self.genesis.validate_ledger(input.ledger)?;
        let (config, sources) = self.take_sources()?;
        recover_owned_kernel_from_checkpoint_with_companion(config, sources, input).map_err(refuse)
    }

    /// Joint checkpoint and native economic suffix, with checked pending-input consumption.
    /// The returned owners remain in explicit market reconciliation wait, without a writer.
    pub fn recover_recorder(
        &mut self,
        input: &CheckpointRecovery<'_>,
        live_limits: crypto_domain::snapshot::SnapshotLimits,
    ) -> Result<super::checkpoint::recovery::RecorderRecovery<'_>, ReplayError> {
        self.recover_recorder_with_guard(input, live_limits, None)
    }

    /// New admission metadata is consumed only with the original holdout owner available.
    pub fn recover_recorder_guarded(
        &mut self,
        input: &CheckpointRecovery<'_>,
        live_limits: crypto_domain::snapshot::SnapshotLimits,
        guard: &crypto_store::holdout::HoldoutLedger,
    ) -> Result<super::checkpoint::recovery::RecorderRecovery<'_>, ReplayError> {
        self.recover_recorder_with_guard(input, live_limits, Some(guard))
    }

    fn recover_recorder_with_guard(
        &mut self,
        input: &CheckpointRecovery<'_>,
        live_limits: crypto_domain::snapshot::SnapshotLimits,
        guard: Option<&crypto_store::holdout::HoldoutLedger>,
    ) -> Result<super::checkpoint::recovery::RecorderRecovery<'_>, ReplayError> {
        self.genesis.validate_ledger(input.ledger)?;
        let seed_at = self.genesis.seed_at();
        let policy = self.policy.clone();
        let (config, sources) = self.take_sources()?;
        match guard {
            Some(guard) => super::checkpoint::recovery::recover_recorder_from_checkpoint_guarded(
                config,
                sources,
                input,
                seed_at,
                &policy,
                live_limits,
                guard,
            ),
            None => super::checkpoint::recovery::recover_recorder_from_checkpoint(
                config,
                sources,
                input,
                seed_at,
                &policy,
                live_limits,
            ),
        }
        .map_err(refuse)
    }

    /// Original guarded recovery also observes activation consumption in its single Tape pass.
    pub fn recover_recorder_guarded_observed(
        &mut self,
        input: &CheckpointRecovery<'_>,
        live_limits: crypto_domain::snapshot::SnapshotLimits,
        guard: &crypto_store::holdout::HoldoutLedger,
        inbox_limits: crypto_store::control_inbox::InboxReadLimits,
    ) -> Result<super::checkpoint::recovery::RecorderRecovery<'_>, ReplayError> {
        self.genesis.validate_ledger(input.ledger)?;
        let seed_at = self.genesis.seed_at();
        let policy = self.policy.clone();
        let (config, sources) = self.take_sources()?;
        super::checkpoint::recovery::recover_recorder_from_checkpoint_guarded_observed(
            config,
            sources,
            input,
            seed_at,
            &policy,
            live_limits,
            guard,
            inbox_limits,
        )
        .map_err(refuse)
    }

    fn take_sources(&mut self) -> Result<(&KernelConfig, Vec<OwnedSymbolSource<'_>>), ReplayError> {
        let books = self
            .books
            .take()
            .ok_or_else(|| refuse("owned seed was already consumed"))?;
        let mut out = Vec::with_capacity(books.len());
        for (symbol, book) in books {
            let source = self
                .genesis
                .sources()
                .iter()
                .find(|source| source.symbol == symbol)
                .ok_or_else(|| refuse("missing original source identity"))?;
            out.push(OwnedSymbolSource {
                symbol,
                book,
                history_start: source.history_start,
                last_close: self.genesis.seed_at(),
                context: self
                    .contexts
                    .get(&symbol)
                    .ok_or_else(|| refuse("missing original context"))?,
                limits: self.policy.stream,
            });
        }
        Ok((&self.config, out))
    }
}
