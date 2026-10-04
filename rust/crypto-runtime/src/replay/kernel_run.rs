//! Kernel replay of one window (PLAN I32 C80-06 · C80-08 · C80-12; ARCHITECTURE §5-7 · §7-1
//! Golden Decision Tape; T38 T92): the lake's 1m bars become a Tape of `StepBatch`es (one barrier
//! per 1m boundary, class order within the step), the run's identity is derived before the first
//! step, and the kernel steps the Tape.
//!
//! Identity (§5-7): `tape_hash` = the chained digest of every step's `decision_at` and event ids in
//! order; the SemanticFingerprint names the engine version, the canonical policy sections
//! (`replay::manifest::compute_config_hash` parts), the recipe set and the contract versions;
//! `RunKey = H(tape_hash, fingerprint, package_set_hash, capability_mask_hash)`.
//!
//! Decisions (canon silent):
//! - **Operator fixture**: a run that needs entries records one inbox row `KILL_CLEAR` on its Tape
//!   (`clear_at`) — the authority path of §4-3; genesis stays `KILL_ENTRIES` until that row
//!   applies (T127). The row is part of the Tape identity.
//! - **Engine version** [`KERNEL_ENGINE_VERSION`] is the fingerprint's bump handle: a code change
//!   that changes a golden output must bump it (T38 "출력이 바뀌었는데 fingerprint가 같으면 실패").
//!   Policies without a serde form (campaign, reservation, sizing, management, protection, fill,
//!   fees) enter as their version name `v3_initial` plus this engine version.
//! - **Capability mask** = the declared tier of the run (`replay::kernel_identity` module docs),
//!   hashed canonically.
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Instant;

use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::canonical::tagged_hash;
use crypto_domain::envelope::{EventEnvelope, Provenance};
use crypto_domain::fingerprint::{RunKey, SemanticFingerprint};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Px, Ts};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_store::holdout::HoldoutLedger;
use serde::Serialize;

use super::manifest::read_history_start;
use super::{ReplayError, compute_grid_closes};
use crate::dump::lsm::{LakeMinutes, MinuteFeed, load_history_book};
use crate::dump::{DumpSource, LakeMonths, split_months};
use crate::funnel::FunnelReport;
use crate::kernel::event::{EnvelopeFacts, EventPayload, StepPayloads, build_envelope};
use crate::kernel::{FaultPlan, Kernel, KernelConfig, KernelPolicies, LedgerSink, SymbolSource};
use crate::perf::campaign::build_spec;

/// Fingerprint bump handle (module docs). v2 (2026-09-27): every `u64_id!` serializes as 16 hex
/// digits and ≥ 2^63 card ids seal (`campaign_id` = `card_id`); a closing campaign cancels its
/// working orders; PIT-bounded step inputs; per-minute catch-up book context; the unmanaged BUILD
/// fill reaches the management matrix after R4; a closed campaign is handed to its book.
/// v3 (2026-09-27, PLAN I38-a): the context layer — settled funding prices the card and trigger
/// cost gates (FUNDING READY where the lake covers), RF3 · RF4 · RF6 and trade-flow micro evidence
/// on the cards (revision payloads carry the lists), `ATR_5m` in the cost inputs, catch-up book
/// steps tagged LATE.
/// v4 (2026-09-27, PLAN I38-b): map producer 7 — the own liquidation map read at every book step,
/// its `LIQ_PRESSURE` item on the cards whose anchor zone holds a cluster (revision payloads carry
/// it; no card creation, gate or size change), context switch `liquidation` in the fingerprint.
/// v5 (2026-09-27, PLAN I38-c): context layer ③ — the lake's macro calendar gives the D-30 windows
/// (book tag `EVENT_WINDOW`, no stage posts, management increase rows blocked, working increase orders
/// cancelled; reduce and protection unchanged) and the US macro daily first releases give the
/// `MACRO_REGIME` card evidence item; switches `event_window` · `macro_regime`, the macro artifact
/// digests and rule constants in the fingerprint. Unchanged since (PLAN I38-f · I38-d add only new
/// `config_hashes`/capability sections, not a decision-path code change): the lake's Kalshi-vs-actual
/// surprise gives `MACRO_SURPRISE`, the §19 classification outbox gives `EVENT_IMPACT` and the
/// `text_fallback` capability, switches `macro_surprise` · `text_layer`. PLAN I38-e (2026-09-28): Deribit
/// DVOL/GEX give `VOL_REGIME` · `OPTIONS_GAMMA` (BTC/ETH only) and the Coinbase-vs-Binance premium gives
/// `CROSS_VENUE`; switches `options_context` · `cross_venue_context`, the two artifact digests and rule
/// constants in the fingerprint.
/// v6 (2026-09-29, PLAN I33 C90-02): perp funding settlements are booked on the held inventory
/// (`kernel::funding`: `funding_1m` rows PIT at the first barrier ≥ `available_at`, mark = the
/// replay's `LAST_1M` close at the settlement instant, `cost.funding_fallback` 0.01 %/8h paid
/// where MISSING) through `CampaignLedger::record_funding`; the equity snapshot (sizing basis)
/// and the closed campaigns' `funding_e16` carry it, so decisions can change through size.
/// v7 (2026-09-29, PLAN I33 C90-02): the management facts the kernel filled with neutral values are
/// wired to their canon producers (`kernel::campaign::manage` module docs): HOLD_CHECKPOINT (R12),
/// the margin re-check at mark (R3), the R10 gates, the higher-TF opposite structure (R7), the
/// THESIS_DEGRADE facts, PULLBACK_RESUME, the PROMOTE verdict and campaign-side effect, REPLAN,
/// R17, PYRAMID eligibility; the entry path honours management increase blocks; a deeper sweep
/// re-computes E·q (T97); fill fees and paid funding enter the campaign cost budget.
/// v8 (2026-09-29, PLAN I33 C90-02): PYRAMID ① / ② orders post through the one entry path
/// (`kernel::campaign::entry::pyramid`: plan, `reserve_pyramid` layer cap `add_risk_r × R_filled ×
/// decay^(n−1)`, campaign loss line, approval, post-only time-boxed order, fill and booking as
/// `LayerKind::Pyramid(n)`); order, capital and fill payloads carry the layer kind; the campaign
/// keeps its entry-card snapshot.
// v9 separates the corrected short-side trigger/management and liquidation OI PIT semantics
// from v8 research artifacts, which were produced on both sides of the direction correction.
// v39 archives original native order/approval/release provenance before terminal removal.
// v41 (PLAN OWN-O, STRATEGY D-41): a FALLBACK classification is an alert only — no SCOUT / new-card
// hold (`SymbolCapabilities.text_fallback`) and no MGMT-01 R10 increase block (`llm_fallback`).
// v42 (I43 C): immutable-source funding full-amount corrections and explicit history holds.
pub const KERNEL_ENGINE_VERSION: &str = "crypto-runtime.kernel.v42";
/// Hash tag of the Tape chain.
pub const TAPE_TAG: &str = "crypto.v3.TapeHash.v1";
/// Chained transitions between two recorded partial-chain marks (the ledger policy's value).
pub const MARK_INTERVAL: u64 = 1024;

/// One step of a Tape.
#[derive(Debug, Clone)]
pub struct TapeStep {
    pub batch: StepBatch,
    pub payloads: StepPayloads,
}

/// A run's Tape and its identity.
#[derive(Debug, Clone)]
pub struct Tape {
    pub steps: Vec<TapeStep>,
    pub tape_hash: Digest32,
}

/// What a kernel replay needs.
#[derive(Debug, Clone)]
pub struct KernelRunSpec {
    pub name: String,
    pub venue: Venue,
    pub symbols: Vec<Symbol>,
    pub from_us: i64,
    pub to_us: i64,
    pub stfs: Vec<Tf>,
    pub trend_bars: u32,
    pub tick: Px,
    pub lake_root: PathBuf,
    pub ledger: PathBuf,
    pub mmr_table: PathBuf,
    pub strategies_root: PathBuf,
    pub registry_manifest: PathBuf,
    /// Instant of the `KILL_CLEAR` inbox row recorded on the Tape (module docs).
    pub clear_at: Option<Ts>,
    /// Context axes are selected through `policies.context`; I47 sentiment/liquidity/cot/
    /// oi_aggregate default OFF and feed only the scenario evidence lists.
    pub policies: KernelPolicies,
    pub faults: FaultPlan,
    /// Contract-vector map injection of every symbol's lane of that sTF (T101); `None` in every
    /// map-driven run.
    pub injection: Option<(Tf, crate::dump::lsm::MapInjection)>,
}

/// What one kernel replay produced.
#[derive(Debug, Clone, Serialize)]
pub struct KernelRunOutcome {
    pub name: String,
    pub run_key: String,
    pub fingerprint_digest: String,
    pub tape_hash: String,
    pub package_set_hash: String,
    pub decision_hash: String,
    pub transitions: u64,
    pub steps: u64,
    /// Partial-chain marks `(ordinal, head)` every [`MARK_INTERVAL`] transitions.
    pub checkpoint_hashes: Vec<(u64, String)>,
    pub funnel: FunnelReport,
    pub quarantined: Vec<Symbol>,
    #[serde(skip)]
    pub fingerprint: Option<SemanticFingerprint>,
    #[serde(skip)]
    pub step_us: Vec<u64>,
    #[serde(skip)]
    pub load_ms: u64,
}

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Campaign(detail.to_string())
}

fn operator_payload(at: Ts) -> Result<EventPayload, ReplayError> {
    Ok(EventPayload::Operator(OperatorCommand::try_from(
        OperatorCommandFields {
            seq: 1,
            nonce: format!("replay-fixture-clear-{}", at.0),
            command: OperatorCommandKind::KillClear,
            reason: "replay fixture: operator KILL_CLEAR recorded on the Tape".to_string(),
            requested_by: "replay-fixture".to_string(),
            requested_at_us: at,
        },
    )?))
}

/// The Tape of `spec` from the lake (module docs).
pub fn build_lake_tape(
    spec: &KernelRunSpec,
    lakes: &BTreeMap<Symbol, LakeMonths<'_>>,
) -> Result<Tape, ReplayError> {
    let mut minutes: BTreeMap<Ts, Vec<(Symbol, crypto_domain::bar::Bar)>> = BTreeMap::new();
    for symbol in &spec.symbols {
        let lake = lakes.get(symbol).ok_or_else(|| refuse("lake of symbol"))?;
        let source = build_source(spec, *symbol);
        let mut feed = LakeMinutes::new(lake, &source);
        for (t0, t1) in split_months(spec.from_us, spec.to_us)? {
            for bar in feed.read_minutes(t0, t1)? {
                minutes
                    .entry(bar.close_time()?)
                    .or_default()
                    .push((*symbol, bar));
            }
        }
    }
    let mut steps = Vec::new();
    let mut boundary = Ts(spec.from_us + Dur::MINUTE.0);
    let mut pending_clear = spec.clear_at;
    while boundary.0 <= spec.to_us {
        let mut events = Vec::new();
        let mut payloads = StepPayloads::new();
        if let Some(clear) = pending_clear.filter(|at| *at <= boundary) {
            let payload = operator_payload(clear)?;
            let envelope = envelope_of(spec.venue, None, clear, &payload)?;
            payloads.insert(envelope.event_id, payload);
            events.push(envelope);
            pending_clear = None;
        }
        let mut present = std::collections::BTreeSet::new();
        for (symbol, bar) in minutes.remove(&boundary).unwrap_or_default() {
            present.insert(symbol);
            let payload = EventPayload::Bar(bar);
            let envelope = envelope_of(spec.venue, Some(symbol), boundary, &payload)?;
            payloads.insert(envelope.event_id, payload);
            events.push(envelope);
        }
        let barrier = BarrierClosed::try_from(BarrierClosedFields {
            boundary,
            present_mask: present,
            closed_at: boundary,
        })?;
        let batch = StepBatch::try_from(StepBatchFields {
            decision_at: boundary,
            boundary,
            events,
            barrier,
        })?;
        steps.push(TapeStep { batch, payloads });
        boundary = Ts(boundary.0 + Dur::MINUTE.0);
    }
    let tape_hash = compute_tape_hash(&steps)?;
    Ok(Tape { steps, tape_hash })
}

/// The chained digest of every step's barrier and event ids, the events of a step in Tape total
/// order (`TapeOrderKey`, then event id): arrival order inside a barrier does not change it (T92).
pub fn compute_tape_hash(steps: &[TapeStep]) -> Result<Digest32, ReplayError> {
    chain_tape_hash(Digest32([0u8; 32]), steps)
}

/// [`compute_tape_hash`] continued from `seed`: chaining the month chunks of one window in order
/// from the zero seed gives the whole window's hash (`super::kernel_stage` streams the Tape).
pub fn chain_tape_hash(seed: Digest32, steps: &[TapeStep]) -> Result<Digest32, ReplayError> {
    let mut hash = seed.0;
    for step in steps {
        crate::kernel::event::sort_step_events(&step.batch, &step.payloads).map_err(refuse)?;
        let at = step.batch.decision_at;
        let mut keyed: Vec<_> = step
            .batch
            .events
            .iter()
            .map(|envelope| {
                let tf = match step.payloads.get(&envelope.event_id) {
                    Some(EventPayload::Bar(bar)) => Some(bar.tf),
                    _ => None,
                };
                let class = step.payloads.get(&envelope.event_id).map_or(
                    crypto_domain::envelope::EventClass::ClockTick,
                    EventPayload::class,
                );
                (
                    crypto_domain::envelope::TapeOrderKey::new(
                        envelope.available_at,
                        class,
                        tf,
                        envelope.symbol,
                        Some(envelope.venue),
                        envelope.venue_seq,
                        envelope.ingest_seq,
                    ),
                    envelope.event_id,
                )
            })
            .collect();
        keyed.sort();
        for (_, event_id) in keyed {
            let mut bytes = hash.to_vec();
            bytes.extend_from_slice(&at.0.to_be_bytes());
            bytes.extend_from_slice(&event_id.0.0);
            hash = tagged_hash(TAPE_TAG, &bytes);
        }
    }
    Ok(Digest32(hash))
}

fn envelope_of(
    venue: Venue,
    symbol: Option<Symbol>,
    available_at: Ts,
    payload: &EventPayload,
) -> Result<EventEnvelope, ReplayError> {
    Ok(build_envelope(
        EnvelopeFacts {
            venue,
            symbol,
            source_event_time: None,
            available_at,
            ingest_seq: None,
            provenance: Provenance::ADirect,
        },
        payload,
    )?)
}

fn build_source(spec: &KernelRunSpec, symbol: Symbol) -> DumpSource {
    DumpSource {
        venue: spec.venue,
        symbol,
        lake_root: spec.lake_root.clone(),
        ledger: spec.ledger.clone(),
        from_us: spec.from_us,
        to_us: spec.to_us,
    }
}

/// Receives every step's chained transitions (ledger order) with the step's barrier.
pub type TransitionObserver<'o> = &'o mut dyn FnMut(Ts, &[crate::chain::DurableTransition]);

/// Loads the run's sources, builds the Tape and the identity, and steps the kernel.
pub fn execute_kernel_run(
    spec: &KernelRunSpec,
    sink: Option<Box<dyn LedgerSink>>,
) -> Result<KernelRunOutcome, ReplayError> {
    execute_kernel_run_observed(spec, sink, None, &mut |_, _| {})
}

/// A run's sources, Tape and identity, loaded before any step (tests build kernels from it).
pub struct LoadedRun {
    pub config: KernelConfig,
    pub fingerprint: SemanticFingerprint,
    pub tape: Tape,
    pub books: BTreeMap<Symbol, crate::dump::book::BarBook>,
    /// Context rows per symbol (`super::context`; absent = none read).
    pub contexts: BTreeMap<Symbol, super::context::ContextSeries>,
    pub history_starts: BTreeMap<Symbol, Ts>,
    pub last_close: Ts,
    pub load_ms: u64,
}

impl LoadedRun {
    /// The kernel's symbol sources (borrowing the loaded books).
    pub fn build_sources(&self) -> Result<Vec<SymbolSource<'_>>, ReplayError> {
        build_symbol_sources(
            &self.books,
            &self.contexts,
            &self.history_starts,
            self.last_close,
        )
    }
}

/// The kernel's symbol sources over loaded books, context rows and history starts.
fn build_symbol_sources<'s>(
    books: &'s BTreeMap<Symbol, crate::dump::book::BarBook>,
    contexts: &'s BTreeMap<Symbol, super::context::ContextSeries>,
    history_starts: &BTreeMap<Symbol, Ts>,
    last_close: Ts,
) -> Result<Vec<SymbolSource<'s>>, ReplayError> {
    books
        .iter()
        .map(|(symbol, book)| {
            Ok(SymbolSource {
                symbol: *symbol,
                book,
                history_start: *history_starts
                    .get(symbol)
                    .ok_or_else(|| refuse("history start"))?,
                last_close,
                context: contexts
                    .get(symbol)
                    .unwrap_or(&super::context::EMPTY_CONTEXT),
            })
        })
        .collect()
}

/// The history books, context rows and history starts of a run's symbols (what the kernel reads
/// beside the Tape), loaded through the holdout read guard.
pub struct RunSources {
    pub books: BTreeMap<Symbol, crate::dump::book::BarBook>,
    pub contexts: BTreeMap<Symbol, super::context::ContextSeries>,
    pub history_starts: BTreeMap<Symbol, Ts>,
    pub last_close: Ts,
}

impl RunSources {
    /// The kernel's symbol sources (borrowing the loaded books).
    pub fn build_sources(&self) -> Result<Vec<SymbolSource<'_>>, ReplayError> {
        build_symbol_sources(
            &self.books,
            &self.contexts,
            &self.history_starts,
            self.last_close,
        )
    }
}

/// Opens the guarded lake reader of every symbol of `spec` (`ledger` = the read guard).
pub fn open_lakes<'g>(
    spec: &KernelRunSpec,
    ledger: &'g HoldoutLedger,
) -> Result<BTreeMap<Symbol, LakeMonths<'g>>, ReplayError> {
    let mut lakes = BTreeMap::new();
    for symbol in &spec.symbols {
        lakes.insert(
            *symbol,
            LakeMonths::open(&build_source(spec, *symbol), ledger)?,
        );
    }
    Ok(lakes)
}

/// Loads the history books and the context rows of `spec` from `lakes` (module docs of
/// [`load_kernel_run`]; the read of every symbol is validated against `ledger` first).
pub fn load_run_sources(
    spec: &KernelRunSpec,
    ledger: &HoldoutLedger,
    lakes: &BTreeMap<Symbol, LakeMonths<'_>>,
) -> Result<RunSources, ReplayError> {
    let grid = spec.stfs.first().copied().unwrap_or(Tf::H1);
    let (first, last) = compute_grid_closes(grid, spec.from_us, spec.to_us)?;
    let mut books = BTreeMap::new();
    let mut contexts = BTreeMap::new();
    let mut starts = BTreeMap::new();
    for symbol in &spec.symbols {
        let history_start = read_history_start(&spec.ledger, *symbol, first)?;
        ledger.validate_read(*symbol, history_start.0, spec.to_us)?;
        let source = build_source(spec, *symbol);
        let lake = lakes.get(symbol).ok_or_else(|| refuse("lake"))?;
        books.insert(
            *symbol,
            load_history_book(lake, &source, history_start, last)?,
        );
        contexts.insert(
            *symbol,
            load_symbol_context(spec, *symbol, lake, history_start)?,
        );
        starts.insert(*symbol, history_start);
    }
    Ok(RunSources {
        books,
        contexts,
        history_starts: starts,
        last_close: last,
    })
}

/// Loads the lake, the history books and the Tape of `spec` (module docs); `transform` edits the
/// Tape before the identity is derived.
pub fn load_kernel_run(
    spec: &KernelRunSpec,
    transform: Option<&dyn Fn(Tape) -> Tape>,
) -> Result<LoadedRun, ReplayError> {
    let started = Instant::now();
    let ledger = HoldoutLedger::load(&spec.ledger)?;
    let captured = super::kernel_input_identity::build_source_hashes(spec)?;
    let lakes = open_lakes(spec, &ledger)?;
    let sources = load_run_sources(spec, &ledger, &lakes)?;
    let tape = build_lake_tape(spec, &lakes)?;
    let tape = match transform {
        Some(transform) => {
            let steps = transform(tape).steps;
            let tape_hash = compute_tape_hash(&steps)?;
            Tape { steps, tape_hash }
        }
        None => tape,
    };
    let (config, fingerprint) = build_kernel_config(spec, &tape)?;
    super::kernel_input_identity::validate_source_hashes(&fingerprint, &captured)?;
    Ok(LoadedRun {
        config,
        fingerprint,
        tape,
        books: sources.books,
        contexts: sources.contexts,
        history_starts: sources.history_starts,
        last_close: sources.last_close,
        load_ms: u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX),
    })
}

/// Context rows of one symbol of `spec` (`super::context`, warm-up from the history start).
fn load_symbol_context(
    spec: &KernelRunSpec,
    symbol: Symbol,
    lake: &LakeMonths<'_>,
    history_start: Ts,
) -> Result<super::context::ContextSeries, ReplayError> {
    let window = super::manifest::RunWindow {
        symbol,
        from_us: spec.from_us,
        to_us: spec.to_us,
        history_start,
    };
    super::load_window_context(lake, &window, spec.policies.context)
}

/// [`execute_kernel_run`] with a Tape transform (tests: shuffled or truncated Tapes) and an
/// observer of the chained transitions.
pub fn execute_kernel_run_observed(
    spec: &KernelRunSpec,
    sink: Option<Box<dyn LedgerSink>>,
    transform: Option<&dyn Fn(Tape) -> Tape>,
    observer: TransitionObserver<'_>,
) -> Result<KernelRunOutcome, ReplayError> {
    let loaded = load_kernel_run(spec, transform)?;
    let sources = loaded.build_sources()?;
    run_tape(
        spec,
        &loaded.config,
        sources,
        &loaded.tape,
        sink,
        (loaded.fingerprint.clone(), loaded.load_ms),
        observer,
    )
}

/// `(kernel config, fingerprint)` of `spec` for `tape`.
pub fn build_kernel_config(
    spec: &KernelRunSpec,
    tape: &Tape,
) -> Result<(KernelConfig, SemanticFingerprint), ReplayError> {
    build_kernel_config_for_tape_hash(spec, tape.tape_hash)
}

/// [`build_kernel_config`] from the Tape's hash alone (a streamed Tape is hashed before any step
/// is materialized for the kernel, `super::kernel_stage`).
pub fn build_kernel_config_for_tape_hash(
    spec: &KernelRunSpec,
    tape_hash: Digest32,
) -> Result<(KernelConfig, SemanticFingerprint), ReplayError> {
    let (recipes, package_set_hash) =
        crate::recipe_cli::load_recipe_catalog(&spec.strategies_root).map_err(refuse)?;
    let macro_ctx = super::context::MacroContext::load_for_symbols(
        &spec.lake_root,
        spec.policies.context,
        (spec.from_us, spec.to_us),
        &spec.symbols,
    )?;
    let text_ctx = super::context::TextContext::load(
        &super::context::text_ctx::outbox_dir(&spec.lake_root),
        spec.policies.context,
        spec.to_us,
    )?;
    let options_ctx =
        super::context::OptionsContext::load(&spec.lake_root, spec.policies.context, spec.to_us)?;
    let cross_venue_ctx = super::context::CrossVenueContext::load_for_symbols(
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
    let mut fingerprint = super::kernel_identity::build_fingerprint(
        spec,
        package_set_hash,
        &macro_ctx.identity(),
        &text_ctx,
        &options_ctx.identity(),
        &cross_venue_ctx.identity(),
    )?;
    super::kernel_input_identity::bind_input_identity(&mut fingerprint, spec, &mmr)?;
    let setup = crate::strategy_registry::bootstrap::RegistrySetup::load(
        &spec.registry_manifest,
        &spec.strategies_root,
    )
    .map_err(refuse)?;
    let config_hash = super::manifest::compute_config_hash(spec.tick, spec.trend_bars)?;
    let capabilities = spec
        .symbols
        .iter()
        .map(|symbol| {
            (
                (
                    Some(*symbol),
                    crypto_domain::capability::Capability::Ohlcv1m,
                ),
                crypto_domain::capability::CapabilityState::Ready,
            )
        })
        .collect();
    let package_registry = setup
        .assemble(
            &fingerprint,
            config_hash,
            spec.symbols.iter().copied().collect(),
            spec.stfs.iter().copied().collect(),
            &spec.policies.scenario,
            capabilities,
        )
        .map_err(refuse)?;
    let run_key = RunKey::derive(
        tape_hash,
        fingerprint.digest()?,
        package_set_hash,
        fingerprint.capability_mask_hash,
    );
    let mut specs = BTreeMap::new();
    for symbol in &spec.symbols {
        specs.insert(*symbol, build_spec(spec.venue, *symbol, &mmr)?);
    }
    let config = KernelConfig {
        run_key,
        venue: spec.venue,
        stfs: spec.stfs.clone(),
        tick: spec.tick,
        trend_bars: usize::try_from(spec.trend_bars).unwrap_or(usize::MAX),
        config_hash,
        policies: spec.policies,
        specs,
        mmr,
        recipes,
        package_registry,
        genesis_at: Ts(spec.from_us),
        faults: spec.faults.clone(),
        injections: spec
            .injection
            .iter()
            .flat_map(|(stf, injection)| {
                spec.symbols
                    .iter()
                    .map(move |symbol| ((*symbol, *stf), injection.clone()))
            })
            .collect(),
        macro_ctx,
        text_ctx,
        options_ctx,
        cross_venue_ctx,
    };
    Ok((config, fingerprint))
}

fn run_tape(
    spec: &KernelRunSpec,
    config: &KernelConfig,
    sources: Vec<SymbolSource<'_>>,
    tape: &Tape,
    sink: Option<Box<dyn LedgerSink>>,
    (fingerprint, load_ms): (SemanticFingerprint, u64),
    observer: TransitionObserver<'_>,
) -> Result<KernelRunOutcome, ReplayError> {
    let mut kernel = Kernel::create(config, sources, sink).map_err(refuse)?;
    let mut marks = Vec::new();
    let mut step_us = Vec::with_capacity(tape.steps.len());
    for step in &tape.steps {
        let clock = Instant::now();
        let chained = kernel.step(&step.batch, &step.payloads).map_err(refuse)?;
        step_us.push(u64::try_from(clock.elapsed().as_micros()).unwrap_or(u64::MAX));
        if !chained.is_empty() {
            observer(step.batch.decision_at, &chained);
        }
        let count = kernel.chain().count();
        let last = marks.last().map_or(0, |(seq, _): &(u64, String)| *seq);
        if count / MARK_INTERVAL > last / MARK_INTERVAL {
            marks.push((count, kernel.chain().head().to_hex()));
        }
    }
    let open: u64 = kernel.open_cards().values().map(|n| *n as u64).sum();
    Ok(KernelRunOutcome {
        name: spec.name.clone(),
        run_key: config.run_key.0.to_hex(),
        fingerprint_digest: fingerprint.digest()?.to_hex(),
        tape_hash: tape.tape_hash.to_hex(),
        package_set_hash: fingerprint.recipe_set_hash.to_hex(),
        decision_hash: kernel.chain().head().to_hex(),
        transitions: kernel.chain().count(),
        steps: tape.steps.len() as u64,
        checkpoint_hashes: marks,
        funnel: kernel.funnel().build_report(Some(open)),
        quarantined: kernel.quarantined().into_iter().collect(),
        fingerprint: Some(fingerprint),
        step_us,
        load_ms,
    })
}
