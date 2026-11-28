//! `Kernel::step`: one 1m barrier through the ARCHITECTURE §5-5 order (PLAN I32 C80-06 · C80-07;
//! STRATEGY §9 EXEC-05 · MGMT-05 평가 순서; T38 T92 T93 T104 T117 T130).
//!
//! Step order at `decision_at` (= barrier `closed_at`):
//! 1. ① `AuthorityChanged` — inbox commands in `inbox_seq` order ([`authority`]); genesis is
//!    `KILL_ENTRIES` and nothing opens before an applied `KILL_CLEAR` (§6-3, T127).
//! 2. ② capability facts → `CapabilityDegraded/Recovered`.
//! 3. Before ③: the funding settlements of every symbol that became visible by the barrier, on
//!    the inventory held ([`funding`]: `funding_1m` rows PIT, the canon fallback where MISSING);
//!    then the fills of the minute that just closed — working increase orders
//!    (`crypto_shadow::fills::evaluate_order_bar`, trade-through booked, queue-capped), reduce-only
//!    exits admitted at the previous step (next bar's open ∓ slip), resting TACTICAL orders — then
//!    every pending `E_rt` with `effective_from ≤ decision_at` ([`protection`]).
//! 4. ③ protection: `crypto_shadow::protection::protection_eval` per campaign with inventory, BTC
//!    first (symbol rank), mark minutes of the Tape (R3).
//! 5. ④ bars: the step's 1m bars (R1), symbol rank; higher TFs are derived (§3-10).
//! 6. ⑤ every symbol's lane closes (map + LSM close rows) and ⑥ the BTC context prefix.
//! 7. ⑦ scenario per symbol (book with `CampaignView` = previous step end state, stage fills since
//!    the last book step), pinned thesis per campaign.
//! 8. ⑧ scenario change requests: common management proposals are answered by the book's single
//!    writer in one bounded pass, before new risk allocation/effects. A same-ACCEPT PROMOTE folds
//!    REPLAN into one request; another revision of the same card/barrier is ORDER_AMBIGUOUS.
//! 9. ⑨ campaign: management first (exits before new risk), then entries (trigger → intent →
//!    sizing → feasibility → allocate → reserve → approve) ([`campaign`]).
//! 10. ⑩ effect gate (`crypto_shadow::effect_gate`) → working orders, exits, cancels.
//! 11. ⑪ the step's transitions in lane order (P0 first, stable within a lane) → ledger append and
//!     DecisionHash chain ([`ledger`]).
//!
//! Pure reduce + apply (§5-9): every stage reads the decision state as it stood when the stage
//! began and writes its durable transitions with the new objects they describe; the step commits
//! only when every stage succeeded (an error leaves the kernel at the previous step). The
//! map / LSM / book reducers of a symbol run inside `catch_unwind` ([`quarantine`]).
//!
//! Decisions (canon silent), besides the module ones:
//! - **Replay input form**: the domain `StepBatch` carries envelopes only; the bodies come beside
//!   it (`event::StepPayloads`), checked against `payload_hash`.
//! - **Bar SSOT source in replay**: the map and trend read a `BarBook` loaded from the lake for the
//!   run window (PIT: every read is bounded by `decision_at`); the Tape's 1m bars drive the lanes,
//!   triggers, fills and marks. A live incremental bar book is the live mode's (not built here).
//! - **One campaign per card**, `campaign_id` = `card_id` (as the C60-10 probe).
//! - **Mark in replay** = S4 `LAST_1M` from the Tape's 1m bar when the Tape has no R3 minute for
//!   the symbol (the lake has no mark series; `B_RECONSTRUCTED`).
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::checkpoint::CheckpointPolicy;
use crypto_campaign::feasibility::MmrTable;
use crypto_campaign::manage::MgmtPolicy;
use crypto_campaign::policy::CampaignRiskPolicy;
use crypto_campaign::pyramid::PyramidPolicy;
use crypto_campaign::reservation::ReservationPolicy;
use crypto_campaign::sizing::SizingPolicy;
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::{Digest32, RecipeVersion};
use crypto_domain::instrument::InstrumentSpec;
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::CardKind;
use crypto_domain::step::StepBatch;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::alignment::BtcZoneState;
use crypto_map::policy::{LsmPolicy, MapPolicy, TrendPolicy};
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_scenario::thesis::ThesisPolicy;
use crypto_scenario::trigger::EntryPolicy;
use crypto_shadow::arms::FillPolicy;
use crypto_shadow::costs::ShadowFeeSchedule;
use crypto_shadow::protection::ProtectionPolicy;

use crate::chain::{ChainError, DurableTransition, HashChain};
use crate::dump::DumpError;
use crate::dump::book::BarBook;
use crate::funnel::FunnelLedger;

mod authority;
pub mod aux_snapshot;
pub mod book_snapshot;
pub mod boundary;
pub mod breakout;
pub mod campaign;
pub mod commitment;
pub mod economics;
pub mod event;
pub mod feed;
mod funding;
pub mod history_snapshot;
pub mod input_snapshot;
pub mod ledger;
pub mod level_ban;
mod market;
mod native_fills;
pub mod order_report;
pub mod payload;
pub mod position_resume;
mod projection;
mod protection;
pub mod quarantine;
mod retention;
pub mod scenario_observation;
pub mod snapshot;
pub mod state;
pub mod step_profile;
pub mod symbol;
pub mod takeover;
pub mod terminal_source;

pub use event::{EventPayload, StepPayloads};
pub use funding::{FundingHistory, FundingHistorySnapshot, FundingSymbolHistorySnapshot};
pub use ledger::{LedgerQueuePolicy, LedgerSink, LedgerSinkError, LedgerStepReport};
pub use quarantine::FaultPlan;
pub use state::{CampaignState, DecisionState};

use campaign::StepCampaign;
use ledger::LedgerTask;
use quarantine::QuarantineBook;
use symbol::{SymbolLane, SymbolStepOut};

/// Original reservation sources per campaign; # unverified initial resource ceiling.
/// This does not allocate storage or change sizing. Exhaustion blocks new risk only.
pub const INITIAL_MARGIN_SOURCE_LIMIT: usize = 1_024;

/// Every policy the kernel reads, each the owner's struct (§12 initial values or an ablation arm).
#[derive(Debug, Clone, Copy)]
pub struct KernelPolicies {
    pub map: MapPolicy,
    pub lsm: LsmPolicy,
    pub trend: TrendPolicy,
    pub scenario: ScenarioPolicy,
    pub entry: EntryPolicy,
    pub thesis: ThesisPolicy,
    pub risk: CampaignRiskPolicy,
    pub reservation: ReservationPolicy,
    pub sizing: SizingPolicy,
    pub management: MgmtPolicy,
    pub protection: ProtectionPolicy,
    pub fill: FillPolicy,
    pub market_input: crate::replay::market_input::MarketInputPolicy,
    pub fees: ShadowFeeSchedule,
    /// HOLD_CHECKPOINT (R12, MGMT-07; `crypto_campaign::checkpoint`).
    pub checkpoint: CheckpointPolicy,
    /// PYRAMID prices and time boxes (MGMT-03; `crypto_campaign::pyramid`).
    pub pyramid: PyramidPolicy,
    pub ledger_queue: ledger::LedgerQueuePolicy,
    /// Bounded original grant provenance, included in the native policy binding.
    pub margin_source_limit: usize,
    /// Context layer switches (`crate::replay::context`, PLAN I38-a).
    pub context: crate::replay::context::ContextSwitches,
}

impl KernelPolicies {
    pub fn v3_initial() -> KernelPolicies {
        let scenario = ScenarioPolicy::v3_initial();
        KernelPolicies {
            map: MapPolicy::v3_initial(),
            lsm: LsmPolicy::v3_initial(),
            trend: TrendPolicy::v3_initial(),
            scenario,
            entry: EntryPolicy::v3_initial(),
            thesis: ThesisPolicy::v3_initial(),
            risk: CampaignRiskPolicy::v3_initial(),
            reservation: ReservationPolicy::INITIAL,
            sizing: SizingPolicy::v3_initial(),
            management: MgmtPolicy::v3_initial(),
            protection: ProtectionPolicy::INITIAL,
            fill: FillPolicy::INITIAL,
            market_input: crate::replay::market_input::MarketInputPolicy::INITIAL,
            checkpoint: CheckpointPolicy::INITIAL,
            pyramid: PyramidPolicy::INITIAL,
            fees: ShadowFeeSchedule {
                maker: scenario.fees.maker,
                taker: scenario.fees.taker,
            },
            ledger_queue: ledger::LedgerQueuePolicy::INITIAL,
            margin_source_limit: INITIAL_MARGIN_SOURCE_LIMIT,
            context: crate::replay::context::ContextSwitches::V3_INITIAL,
        }
    }
}

/// Fixed inputs of one run.
#[derive(Debug, Clone)]
pub struct KernelConfig {
    pub run_key: RunKey,
    pub venue: Venue,
    /// Card sTFs, ascending (the first is the finest).
    pub stfs: Vec<Tf>,
    /// Scenario price grid (`map dump --tick`).
    pub tick: Px,
    pub trend_bars: usize,
    /// Replay identity pinned on cards (`replay::manifest::compute_config_hash`).
    pub config_hash: Digest32,
    pub policies: KernelPolicies,
    /// Instrument specs of the traded symbols (sizing, feasibility, fills).
    pub specs: BTreeMap<Symbol, InstrumentSpec>,
    pub mmr: MmrTable,
    /// Pinned recipe versions per card kind (the recipe catalog).
    pub recipes: BTreeMap<CardKind, Vec<RecipeVersion>>,
    /// I41 immutable full bodies and initial active generation. Consumer migration is I42/I43.
    pub package_registry: crate::strategy_registry::PackageRegistry,
    /// v3 genesis instant (§6-3: inbox rows requested before it do not apply).
    pub genesis_at: Ts,
    /// Failure injection for the F22 / T104 tests; empty in every run.
    pub faults: FaultPlan,
    /// Contract-vector map injections per `(symbol, sTF)` (T101 FX-0918-B); empty in every
    /// map-driven run.
    pub injections: BTreeMap<(Symbol, Tf), crate::dump::lsm::MapInjection>,
    /// The run's macro calendar and daily series (`crate::replay::context::macro_ctx`, PLAN I38-c);
    /// empty when both macro switches are off.
    pub macro_ctx: crate::replay::context::MacroContext,
    /// The run's §19 classification outbox (`crate::replay::context::text_ctx`, PLAN I38-d); empty when the
    /// TEXT switch is off.
    pub text_ctx: crate::replay::context::TextContext,
    /// The run's Deribit options inputs (`crate::replay::context::options_ctx`, PLAN I38-e); empty when the
    /// options switch is off.
    pub options_ctx: crate::replay::context::OptionsContext,
    /// The run's cross-venue premium inputs (`crate::replay::context::cross_venue_ctx`, PLAN I38-e); empty when
    /// the cross-venue switch is off.
    pub cross_venue_ctx: crate::replay::context::CrossVenueContext,
}

/// One symbol's bar source for the run.
pub struct SymbolSource<'a> {
    pub symbol: Symbol,
    pub book: &'a BarBook,
    pub history_start: Ts,
    pub last_close: Ts,
    /// Context rows of the run (`crate::replay::context`; `EMPTY_CONTEXT` without context).
    pub context: &'a crate::replay::context::ContextSeries,
}

/// Native seed history transferred to the kernel, then extended from its admitted minute Tape.
pub struct OwnedSymbolSource<'a> {
    pub symbol: Symbol,
    pub book: BarBook,
    pub history_start: Ts,
    pub last_close: Ts,
    pub context: &'a crate::replay::context::ContextSeries,
    pub limits: crypto_map::producers::StreamLimits,
}

#[derive(Debug, thiserror::Error)]
pub enum KernelError {
    #[error("position resume requires reconciliation of an economic suffix")]
    PositionResumeSuffix,
    #[error("checkpoint physical byte budget exhausted before publication")]
    CheckpointBudget,
    #[error("step batch: {0}")]
    Batch(String),
    #[error("step at {at:?} does not follow the last step {last:?}")]
    OutOfOrder { at: Ts, last: Ts },
    #[error(transparent)]
    Dump(#[from] DumpError),
    #[error(transparent)]
    Chain(#[from] ChainError),
    #[error(transparent)]
    Contract(#[from] crypto_domain::error::ContractError),
    #[error(transparent)]
    Time(#[from] crypto_domain::time::TimeError),
    #[error("ledger: {0}")]
    Ledger(String),
    #[error("campaign stage: {0}")]
    Campaign(String),
    #[error("funding reconciliation held: {0:?}")]
    FundingHold(Box<funding::correction::FundingHold>),
    #[error("protection stage: {0}")]
    Protection(String),
}

/// Transitions of the step in kernel order, before lane ordering.
#[derive(Debug, Default)]
pub struct StepWork {
    /// Compact position ownership also fences consumption-only control/cursor changes.
    pub(crate) force_accounting: bool,
    pub transitions: Vec<DurableTransition>,
    pub(crate) native_consumptions: Vec<boundary::NativeConsumption>,
    pub(crate) run_key: Option<RunKey>,
    /// Earlier protection-stage drops join the same funnel as campaign/effect-stage drops.
    pub(crate) drops: campaign::StepDrops,
}

impl StepWork {
    pub fn push<T: serde::Serialize>(
        &mut self,
        kind: crypto_domain::transition::DurableTransitionKind,
        at: Ts,
        payload: &T,
    ) -> Result<(), KernelError> {
        self.transitions
            .push(DurableTransition::build(kind, at, payload)?);
        Ok(())
    }
}

/// The kernel of one run (module docs).
pub struct Kernel<'a> {
    config: &'a KernelConfig,
    snapshot_binding: Result<snapshot::KernelStateBinding, String>,
    lanes: Vec<SymbolLane<'a>>,
    state: DecisionState,
    ledger: LedgerTask<'a>,
    quarantine: QuarantineBook,
    funnel: FunnelLedger,
    scenario_evaluations: Vec<scenario_observation::ScenarioEvaluation>,
    /// D-74 readmodel: each open card's last entry-score reading (projection only; not in the
    /// decision state or a snapshot — empty after a restart until the card is scored again).
    card_scores: BTreeMap<crypto_domain::ids::CardId, campaign::CardScore>,
    btc_states: Vec<BtcZoneState>,
    last_decision_at: Option<Ts>,
    current_marks: BTreeMap<Symbol, (Px, Ts)>,
    profile: step_profile::StepProfile,
}

/// The decision boundary and its explicitly selected package authority travel together.
struct BookBarrier<'a> {
    at: Ts,
    packages: &'a dyn crypto_scenario::book::CardPackageSelector,
}

impl<'a> Kernel<'a> {
    /// A kernel at genesis (`KILL_ENTRIES`, empty books); `sink` = the ledger, `None` in a replay
    /// that keeps the chain only.
    pub fn create(
        config: &'a KernelConfig,
        sources: Vec<SymbolSource<'a>>,
        sink: Option<Box<dyn LedgerSink + 'a>>,
    ) -> Result<Kernel<'a>, KernelError> {
        let mut sources = sources;
        sources.sort_by_key(|source| crypto_domain::symbol::symbol_rank(source.symbol));
        let mut lanes = Vec::new();
        for source in sources {
            lanes.push(SymbolLane::create(config, source)?);
        }
        Self::create_with_lanes(config, lanes, sink)
    }

    /// Same decision/effect pipeline with sources owned by the kernel for incremental history.
    pub fn create_owned(
        config: &'a KernelConfig,
        mut sources: Vec<OwnedSymbolSource<'a>>,
        sink: Option<Box<dyn LedgerSink + 'a>>,
    ) -> Result<Kernel<'a>, KernelError> {
        sources.sort_by_key(|source| crypto_domain::symbol::symbol_rank(source.symbol));
        let mut lanes = Vec::new();
        for source in sources {
            lanes.push(SymbolLane::create_owned(config, source)?);
        }
        Self::create_with_lanes(config, lanes, sink)
    }

    fn create_with_lanes(
        config: &'a KernelConfig,
        lanes: Vec<SymbolLane<'a>>,
        sink: Option<Box<dyn LedgerSink + 'a>>,
    ) -> Result<Kernel<'a>, KernelError> {
        // A binding failure blocks checkpoint import/export; it never substitutes a default
        // identity or changes the normal decision reducer's behavior.
        let snapshot_binding =
            snapshot::binding::capture(config, &lanes).map_err(|error| error.to_string());
        let mut state = DecisionState::genesis(config.genesis_at);
        state.package_registry = config.package_registry.clone();
        Ok(Kernel {
            config,
            snapshot_binding,
            lanes,
            state,
            ledger: LedgerTask::new(
                HashChain::genesis(&config.run_key),
                sink,
                config.policies.ledger_queue,
            ),
            quarantine: QuarantineBook::default(),
            funnel: FunnelLedger::default(),
            scenario_evaluations: Vec::new(),
            card_scores: BTreeMap::new(),
            btc_states: Vec::new(),
            last_decision_at: None,
            current_marks: BTreeMap::new(),
            profile: step_profile::StepProfile::default(),
        })
    }

    pub fn chain(&self) -> &HashChain {
        self.ledger.chain()
    }

    /// Wall-clock split of the steps so far (measurement only, `step_profile`).
    pub fn step_profile(&self) -> &step_profile::StepProfile {
        &self.profile
    }

    /// Positions a freshly created kernel at a given decision state, chain head and last barrier
    /// (test fixtures that place a campaign; the queue is emptied).
    pub fn restore_state(&mut self, state: DecisionState, chain: HashChain, last: Option<Ts>) {
        // A thin restore cannot rebuild lanes after a failed write. Keep the failed state's
        // queue/chain/evidence intact; verified recovery uses a freshly created kernel.
        if self.ledger.validate_writer_health().is_err() {
            return;
        }
        self.state = state;
        self.ledger.restore_chain(chain);
        self.last_decision_at = last;
    }

    /// Installs the ledger sink of a recovered kernel (`crate::recovery`); the rows the ledger
    /// never received stay queued and commit with the next step.
    pub fn replace_sink(&mut self, sink: Option<Box<dyn LedgerSink + 'a>>) {
        self.ledger.replace_sink(sink);
    }

    /// Apply the resident census to the existing ledger owner; this grants no execution right.
    pub fn set_storage_watermark(&mut self, watermark: crypto_store::ledger::Watermark) {
        self.ledger.set_watermark(watermark);
    }

    /// Physical health from the original sink; no new writer or execution right.
    pub fn read_ledger_health(
        &self,
    ) -> Result<Option<crypto_store::ledger::LedgerHealth>, KernelError> {
        self.ledger.read_ledger_health()
    }

    /// One P3 WAL attempt; queued work and the native chain remain unchanged.
    pub fn try_ledger_wal_maintenance(&mut self) -> Result<ledger::LedgerWalAttempt, KernelError> {
        self.ledger.try_ledger_wal_maintenance()
    }

    /// One-way terminal failure from the original writer; verified recovery is required.
    pub fn record_ledger_writer_failure(&mut self, detail: String) {
        self.ledger.record_writer_failure(detail);
    }

    pub fn genesis_at(&self) -> Ts {
        self.config.genesis_at
    }

    pub fn state(&self) -> &DecisionState {
        &self.state
    }

    /// Actual admitted M1 history tails; transport plans must not infer them from a cut clock.
    pub fn read_native_minute_tails(&self) -> BTreeMap<Symbol, Option<Ts>> {
        self.lanes
            .iter()
            .map(|lane| (lane.symbol(), lane.bar_book().latest_minute_close()))
            .collect()
    }

    /// All original owned lanes can reconstruct exactly their first, unadmitted seed minute.
    pub fn read_seed_tail_reconstruction_ready(&self) -> bool {
        self.lanes.len() == crypto_domain::symbol::CORE_SYMBOLS.len()
            && self
                .lanes
                .iter()
                .all(|lane| lane.read_seed_tail_reconstruction_ready())
    }

    pub fn read_run_key(&self) -> crypto_domain::fingerprint::RunKey {
        self.config.run_key
    }

    pub fn funnel(&self) -> &FunnelLedger {
        &self.funnel
    }

    /// Appends the pointer row of a checkpoint file (`crate::recovery::write_checkpoint_file`).
    pub fn record_checkpoint(
        &mut self,
        file: crypto_store::ledger::CheckpointFile,
        at: Ts,
    ) -> Result<(), KernelError> {
        self.ledger.record_checkpoint(file, at)
    }

    pub fn ledger_report(&self) -> LedgerStepReport {
        self.ledger.report()
    }

    /// Durable chain/last P1 accounting boundary versus queued, unconfirmed work. This is
    /// persistence metadata, never a trading input (lag does not change decision semantics).
    pub fn confirmation(&self) -> boundary::LedgerConfirmation {
        self.ledger.confirmation()
    }

    /// The confirmed ledger owner section; scenario/market/decision owners are separate.
    pub fn capture_ledger_snapshot(
        &self,
        at: Ts,
    ) -> Result<ledger::snapshot::LedgerTaskSnapshot, KernelError> {
        if self.last_decision_at.unwrap_or(self.config.genesis_at) != at {
            return Err(KernelError::Ledger(
                "checkpoint is not at the last completed cut".into(),
            ));
        }
        self.ledger.capture_snapshot(self.config.run_key, at)
    }

    pub fn quarantined(&self) -> BTreeSet<Symbol> {
        self.quarantine.frozen()
    }

    /// Open cards per symbol now (the funnel's in-progress cross-check).
    pub fn open_cards(&self) -> BTreeMap<Symbol, usize> {
        self.lanes
            .iter()
            .map(|lane| (lane.symbol(), lane.open_card_count()))
            .collect()
    }

    /// One barrier (module docs); returns the transitions the step chained (ledger order).
    pub fn step(
        &mut self,
        batch: &StepBatch,
        payloads: &StepPayloads,
    ) -> Result<Vec<DurableTransition>, KernelError> {
        self.step_with_current_quotes(batch, payloads, &[], &[])
    }

    /// The ordinary scenario/campaign pipeline and current protection share one fence.
    pub fn step_with_current_quotes(
        &mut self,
        batch: &StepBatch,
        payloads: &StepPayloads,
        marks: &[position_resume::CurrentMark],
        trades: &[position_resume::CurrentTrade],
    ) -> Result<Vec<DurableTransition>, KernelError> {
        let at = batch.decision_at;
        if let Some(last) = self.last_decision_at
            && at <= last
        {
            return Err(KernelError::OutOfOrder { at, last });
        }
        use step_profile::StepStage as Stage;
        self.ledger.validate_capacity()?;
        let clock = std::time::Instant::now();
        let inputs = event::sort_step_events(batch, payloads)?;
        funding::apply_observations(&mut self.lanes, &inputs, at)?;
        let mut work = StepWork {
            run_key: Some(self.config.run_key),
            ..StepWork::default()
        };
        self.profile.record(Stage::Inputs, clock);
        let clock = std::time::Instant::now();
        let mut state = self.state.clone();
        self.profile.record(Stage::StateClone, clock);
        let clock = std::time::Instant::now();
        retention::apply_retention_audits(&mut state, &inputs.retention_audits, at, &mut work)?;
        authority::apply_authority(&mut state, &inputs, self.config, at, &mut work)?;
        authority::apply_capabilities(&mut state, &inputs.capabilities, at, &mut work)?;
        market::apply_market_inputs(
            &mut state,
            &mut self.lanes,
            self.config,
            &inputs,
            at,
            &mut work,
        )?;
        authority::apply_package_activations(
            &mut state,
            &inputs.package_activations,
            self.config.genesis_at,
            at,
            &mut work,
        )?;
        for lane in &mut self.lanes {
            lane.record_marks(&inputs, at);
        }
        funding::release::apply_verified_releases(&mut state, at, &mut work)?;
        native_fills::record_pending_funding_holds(&mut state, at, &mut work)?;
        funding::apply_funding_settlements(&mut state, &self.lanes, self.config, at, &mut work)?;
        self.profile.record(Stage::Inputs, clock);
        let clock = std::time::Instant::now();
        protection::apply_minute_fills(
            &mut state,
            &mut self.lanes,
            self.config,
            &inputs,
            at,
            &mut work,
        )?;
        protection::apply_pending_stops(&mut state, at, &mut work)?;
        for mark in marks {
            if mark.price.0 <= 0
                || mark.source_at > at
                || !matches!(
                    mark.basis,
                    crypto_shadow::protection::JudgeBasis::MarkWs
                        | crypto_shadow::protection::JudgeBasis::MarkSampled
                )
            {
                return Err(KernelError::Protection(
                    "current mark price/time/basis differs".into(),
                ));
            }
            self.apply_mark_protection(&mut state, &mut work, *mark, at)?;
        }
        for trade in trades {
            if trade.price.0 <= 0 || trade.source_at > at {
                return Err(KernelError::Protection(
                    "current trade price/time differs".into(),
                ));
            }
            self.apply_trade_reduce(&mut state, &mut work, *trade, at)?;
        }
        protection::evaluate_protection(&mut state, &self.lanes, self.config, at, &mut work)?;
        self.profile.record(Stage::Protection, clock);
        let clock = std::time::Instant::now();
        let views = self.state.build_campaign_views();
        let fills = state.pending_fill_facts.clone();
        let previous_registry = self.state.package_registry.clone();
        let previous_capabilities = self.state.capabilities.clone();
        let packages = crate::strategy_registry::RegistryCardSelector {
            current: &state.package_registry,
            previous: &previous_registry,
            observed: &state.capabilities,
            previous_observed: &previous_capabilities,
            barrier: at,
            previous_barrier: self.last_decision_at.or(Some(self.config.genesis_at)),
        };
        self.profile.record(Stage::BookInputs, clock);
        let symbol_out =
            self.apply_scenario_stages(&views, &fills, &inputs, at, &packages, &mut work)?;
        let clock = std::time::Instant::now();
        for out in &symbol_out {
            if let (Some(symbol), true) = (out.symbol, out.book.is_some()) {
                state.pending_fill_facts.remove(&symbol);
                if self.config.policies.entry.broken_level_ban
                    && let Some(lane) = self.lanes.iter().find(|lane| lane.symbol() == symbol)
                {
                    level_ban::update_level_bans(
                        &mut state,
                        &self.config.policies.entry,
                        lane,
                        out,
                        &views,
                        at,
                    )?;
                }
                state.record_closures_reported(symbol, &views);
            }
        }
        let mut step_campaign = StepCampaign::new(self.config, at, &self.btc_states);
        step_campaign.apply(
            &mut state,
            &mut self.lanes,
            &symbol_out,
            &self.quarantine.frozen(),
            &mut work,
        )?;
        funding::retain_inventory_histories(&mut state, self.config, at)?;
        breakout::apply_breakout(&mut state, &self.lanes, self.config, &inputs, at, &mut work)?;
        self.profile.record(Stage::Campaign, clock);
        let clock = std::time::Instant::now();
        work.force_accounting = state.last_inbox_seq != self.state.last_inbox_seq
            || state.retention_audit != self.state.retention_audit;
        self.ledger
            .bind_accounting(&state, self.config, at, &mut work)?;
        for (key, count) in work.drops {
            *step_campaign.drops.entry(key).or_default() += count;
        }
        self.funnel
            .record_step(at, &work.transitions, &symbol_out, &step_campaign.drops);
        let scores = std::mem::take(&mut step_campaign.scores);
        let chained = self.ledger.submit(work.transitions)?;
        self.profile.record(Stage::Ledger, clock);
        for out in symbol_out {
            for evaluation in out.scenario_evaluations {
                scenario_observation::record_latest(&mut self.scenario_evaluations, evaluation);
            }
        }
        state.last_decision_at = Some(at);
        self.state = state;
        self.last_decision_at = Some(at);
        for mark in marks {
            self.current_marks.insert(mark.symbol, (mark.price, at));
        }
        funding::retain_observations(&mut self.lanes, &self.state, at);
        // D-74 readmodel: each card's last score reading, kept while the card is open.
        self.card_scores.extend(scores);
        if !self.card_scores.is_empty() {
            let open: BTreeSet<crypto_domain::ids::CardId> = self
                .lanes
                .iter()
                .flat_map(|lane| lane.book().read_open_card_ids())
                .collect();
            self.card_scores.retain(|card, _| open.contains(card));
        }
        Ok(chained)
    }

    /// ④ ⑤ ⑥ ⑦ for every symbol (module docs), each symbol inside its fault domain.
    fn apply_scenario_stages(
        &mut self,
        views: &BTreeMap<Symbol, Vec<crypto_domain::campaign::CampaignView>>,
        fills: &BTreeMap<Symbol, Vec<crypto_scenario::book::FillFact>>,
        inputs: &event::StepInputs,
        at: Ts,
        packages: &dyn crypto_scenario::book::CardPackageSelector,
        work: &mut StepWork,
    ) -> Result<Vec<SymbolStepOut>, KernelError> {
        let clock = std::time::Instant::now();
        let mut outs = self.apply_bar_stages(views, fills, inputs, at, packages, work)?;
        self.profile
            .record(step_profile::StepStage::Bars, clock);
        let clock = std::time::Instant::now();
        self.apply_book_stages(
            views,
            fills,
            inputs,
            BookBarrier { at, packages },
            &mut outs,
            work,
        )?;
        self.profile
            .record(step_profile::StepStage::Book, clock);
        for out in &outs {
            for transition in &out.transitions {
                work.transitions.push(transition.clone());
            }
        }
        Ok(outs)
    }

    /// ④ ⑤ ⑥ per symbol (module docs).
    fn apply_bar_stages(
        &mut self,
        views: &BTreeMap<Symbol, Vec<crypto_domain::campaign::CampaignView>>,
        fills: &BTreeMap<Symbol, Vec<crypto_scenario::book::FillFact>>,
        inputs: &event::StepInputs,
        at: Ts,
        packages: &dyn crypto_scenario::book::CardPackageSelector,
        work: &mut StepWork,
    ) -> Result<Vec<SymbolStepOut>, KernelError> {
        let faults = &self.config.faults;
        let mut outs = Vec::new();
        for lane in &mut self.lanes {
            let symbol = lane.symbol();
            let event_id = inputs.bar_event(symbol);
            let campaigns = views.get(&symbol).cloned().unwrap_or_default();
            let symbol_fills = fills.get(&symbol).cloned().unwrap_or_default();
            let catchup = crate::replay::driver::BookContext {
                campaigns: &campaigns,
                fills: &symbol_fills,
                btc: &self.btc_states,
                packages,
                late: true,
            };
            let guarded = self
                .quarantine
                .run_guarded(symbol, event_id, at, faults, || {
                    lane.apply_bars_and_closes(inputs, at, &catchup)
                });
            match guarded {
                quarantine::Guarded::Ran(result) => outs.push(result?),
                quarantine::Guarded::Frozen => outs.push(SymbolStepOut::frozen(symbol)),
                quarantine::Guarded::Quarantined(payload) => {
                    work.push(
                        crypto_domain::transition::DurableTransitionKind::EventQuarantined,
                        at,
                        &payload,
                    )?;
                    outs.push(SymbolStepOut::frozen(symbol));
                }
            }
            // ⑥ right after BTC's ④ ⑤ (BTC is first in rank): the catch-up book steps of the
            // other symbols in this step read BTC's states of this step, cut at their minute.
            if symbol == Symbol::BTC {
                self.btc_states.extend(lane.take_btc_states());
                self.btc_states.sort_by_key(|s| s.available_at);
            }
        }
        Ok(outs)
    }

    /// ⑦ per symbol (module docs).
    fn apply_book_stages(
        &mut self,
        views: &BTreeMap<Symbol, Vec<crypto_domain::campaign::CampaignView>>,
        fills: &BTreeMap<Symbol, Vec<crypto_scenario::book::FillFact>>,
        inputs: &event::StepInputs,
        barrier: BookBarrier<'_>,
        outs: &mut [SymbolStepOut],
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let BookBarrier { at, packages } = barrier;
        let faults = &self.config.faults;
        for (index, lane) in self.lanes.iter_mut().enumerate() {
            let symbol = lane.symbol();
            if self.quarantine.is_frozen(symbol) {
                continue;
            }
            let event_id = inputs.bar_event(symbol);
            let campaigns = views.get(&symbol).cloned().unwrap_or_default();
            let fills = fills.get(&symbol).cloned().unwrap_or_default();
            let btc = &self.btc_states;
            let out = &mut outs[index];
            let guarded = self
                .quarantine
                .run_guarded(symbol, event_id, at, faults, || {
                    lane.apply_book(at, out, &campaigns, &fills, btc, packages)
                });
            match guarded {
                quarantine::Guarded::Ran(result) => result?,
                quarantine::Guarded::Frozen => {}
                quarantine::Guarded::Quarantined(payload) => {
                    work.push(
                        crypto_domain::transition::DurableTransitionKind::EventQuarantined,
                        at,
                        &payload,
                    )?;
                    outs[index].frozen = true;
                }
            }
        }
        Ok(())
    }
}
