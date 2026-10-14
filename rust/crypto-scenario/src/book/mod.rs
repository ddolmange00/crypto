//! ScenarioBook: the single writer of `ScenarioRevision` (STRATEGY §5 SC-CORE 생성 조건 · 상태
//! 3축과 카드 수명 · 재진입과 TTL · 심볼 안 충돌; ARCHITECTURE §1-1 "ScenarioRevision 단일 writer",
//! §1-3 crypto-scenario row, §5-5 step ⑦; PLAN I26 C50-01~05, T30 · T59 · T60 · T11). Pure and
//! deterministic: the same book and step input give the same revisions, funnel, verdicts and
//! signals; re-applying a step (`decision_at` equal to the last one) is a no-op.
//!
//! Step order: fills → campaign closures (CLOSED) → TTL (EXPIRED / `SCOUT_UNCONFIRMED`) → track
//! re-keys (every open card follows its track to the view id the LSM continuity gave it, REVISED,
//! so the ⑥ dedupe key never goes stale) → per
//! symbol (BTC … BNB) and sTF (4H before 1H, so a same-bar 4H card wins the dedupe key, T72):
//! LevelEvents grouped by bar close — LEVEL_EXPIRE first (invalidation beats trigger on the same
//! bar, T11), then branch events (TRIGGERED / INVALIDATED(PAIR)), tag events, TOUCH binding, card
//! creation — then view revisions (REVISED / INVALIDATED(ROOM), T66) → arbitration of the cards
//! created or TRIGGERED in the step (`arbitrate::arbitrate_symbol`).
//!
//! Lifecycle rows implemented (SC-CORE 수명표): creation ①~⑧ → CREATED with the card ARMED
//! (the CREATED revision's snapshot is already ARMED); gate failure → funnel only; ARMED +
//! APPROACHING geometry change → REVISED, gate fail → INVALIDATED(ROOM); ARMED + own branch event →
//! TRIGGERED (a REVISED revision whose snapshot is TRIGGERED); ARMED + partner branch first with no
//! fill → INVALIDATED(PAIR); ARMED without fill at TTL → EXPIRED; ARMED with fill, not TRIGGERED, at
//! TTL → signal `SCOUT_UNCONFIRMED`; entry campaign CLOSED → CLOSED. Fills and campaigns are inputs
//! (empty in map/scenario-only replay).
//!
//! Decisions (canon silent):
//! - Revision kinds are the ARCHITECTURE §2 set; lifecycle moves without their own kind
//!   (TRIGGERED, CLOSED) are REVISED revisions whose snapshot carries the new lifecycle, caused by
//!   the LevelEvent / `CampaignClosed`.
//! - A card created at LEVEL_APPROACH binds the next TOUCH of its track (REVISED: `touch_id`,
//!   `episode_id`, frozen geometry, I/E/net_room_r re-priced); an ARMED card without fills
//!   re-binds every new TOUCH of the track (SCOUT arms once per `(card_id, episode_id)`). Binding
//!   never invalidates: only an APPROACHING geometry change does (canon row); a stage re-check at
//!   posting skips a stage whose room failed (T67).
//! - Creation candidates: LEVEL_APPROACH and TOUCH events (L02 · L03 · L15 · L16; TOUCH wins when
//!   both are in one bar, "L02 TOUCH 소급"), per kind of the pair of the track's `a`, skipped while
//!   an open card of that kind is on the track, and at most once per consume key (the TOUCH's
//!   `touch_id`, else the approach episode): a new TOUCH after a TTL expiry makes a new card (T60).
//!   Each kind of the pair is gated on its own; a pair may be created with one card when the other
//!   fails (T29: only the cards that pass are ARMED). The dedupe guard ⑥ runs before the gate so a
//!   late same-level card is recorded as DUPLICATE evidence (T72), not as ROOM_FAIL.
//! - A card on a track whose level expired (LEVEL_EXPIRE) and that has no fill is EXPIRED with the
//!   event as cause (no further event can trigger it).
//! - Terminal cards leave the book at the end of the step that closed them (their last snapshot is
//!   in the step output); branch firings, consumed keys and seen event keys are kept for the
//!   longest TTL / conflict window and dropped with the track's LEVEL_EXPIRE.
mod change;
mod create;
mod evidence;
mod input;
mod package_create;
mod package_review;
mod packages;
pub use packages::{
    CardPackageAssessment, CardPackageBinding, CardPackageRequest, CardPackageReview,
    CardPackageReviewRequest, CardPackageSelection, CardPackageSelector, NoPackages,
    PackageDecisionRecord, PackageReviewRecord,
};
mod lifecycle;
mod pricing;
mod revise;
pub mod snapshot;
mod view;

use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::error::ContractError;
use crypto_domain::ids::{CardId, LevelTrackId};
use crypto_domain::level::LevelEventKey;
use crypto_domain::num::{Dur, NumError, Ts};
use crypto_domain::scenario::{
    CardKind, EntryStage, RevisionCause, ScenarioCard, ScenarioCardFields, ScenarioLifecycle,
    ScenarioRevision, ScenarioRevisionFields, ScenarioRevisionKind,
};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::policy::LsmPolicy;
use crypto_map::targets::TargetError;

pub use input::{
    CardSignal, CostInput, CostInputMismatch, CostInputs, FillFact, FunnelRecord, LiqFeed,
    MicroFeed, ProvisionalOrigin, RevisionRecord, StepInput, StepOutput, StfStep, SymbolEvidence,
    SymbolStep, TextFeed, TrackSweep, WhyNot,
};
pub use view::CardContext;

use crate::cards::policy::{PolicyError, ScenarioPolicy};
use crate::cards::{CardError, StagePlanEntry, TargetPlan};
use crate::pairing::ConsumeKey;
use crate::room_gate::{AnchorGeometry, CardGate};
use crate::tags::BranchFiring;
use crate::ttl::TtlError;

/// Why a step was refused (input contract or arithmetic; trading rejections are funnel records).
#[derive(Debug, Clone, PartialEq, thiserror::Error)]
pub enum BookError {
    #[error("book input: {rule}")]
    Input { rule: &'static str },
    #[error(transparent)]
    Policy(#[from] PolicyError),
    #[error(transparent)]
    Card(#[from] CardError),
    #[error(transparent)]
    Target(#[from] TargetError),
    #[error(transparent)]
    Ttl(#[from] TtlError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

fn input_error(rule: &'static str) -> BookError {
    BookError::Input { rule }
}

/// One card in the book with the state the domain card does not carry.
#[derive(Debug, Clone)]
pub(crate) struct BookCard {
    pub card: ScenarioCard,
    pub package_review: Option<PackageReviewRecord>,
    pub created_by: LevelEventKey,
    /// The other card of the pair created by the same event, if it passed.
    pub pair: Option<CardId>,
    pub consume: ConsumeKey,
    pub anchor: AnchorGeometry,
    pub gate: CardGate,
    pub stage_plan: Vec<StagePlanEntry>,
    pub target_plan: TargetPlan,
    pub filled: BTreeSet<EntryStage>,
    pub triggered_by: Option<LevelEventKey>,
    /// `SCOUT_UNCONFIRMED` already signalled (T59).
    pub scout_unconfirmed: bool,
    /// The card's first stage fill (D-6 ⓑ: the `SCOUT_UNCONFIRMED` TTL counts from it).
    pub first_fill_at: Option<Ts>,
    /// At most one management revision of this card per decision barrier (step ⑧).
    pub management_changed_at: Option<Ts>,
}

impl BookCard {
    fn is_open(&self) -> bool {
        matches!(
            self.card.lifecycle,
            ScenarioLifecycle::Armed | ScenarioLifecycle::Triggered
        )
    }
}

/// Scenario book of every symbol and sTF.
#[derive(Debug, Clone, Default)]
pub struct ScenarioBook {
    pub(crate) cards: BTreeMap<CardId, BookCard>,
    /// Consume keys per track with the time they were consumed.
    pub(crate) consumed: BTreeMap<LevelTrackId, BTreeMap<ConsumeKey, Ts>>,
    /// Last creation time per (track, kind) — the F variant's "first episode after the flip".
    pub(crate) last_created: BTreeMap<(LevelTrackId, CardKind), Ts>,
    pub(crate) firings: Vec<BranchFiring>,
    pub(crate) seen: BTreeSet<LevelEventKey>,
    pub(crate) last_step: Option<Ts>,
}

/// Mutable step context shared by the step phases.
pub(crate) struct StepContext<'a, 'p> {
    pub input: &'a StepInput<'a>,
    pub policy: &'p ScenarioPolicy,
    pub lsm: &'p LsmPolicy,
    pub out: StepOutput,
    /// Per-symbol evidence feeds of the step (empty = no feed; lists are then kept).
    pub evidence: &'a [SymbolEvidence<'a>],
    /// Cards created or TRIGGERED in this step (arbitration input).
    pub touched: BTreeSet<CardId>,
}

impl ScenarioBook {
    pub fn create() -> Self {
        Self::default()
    }

    /// Time of the last applied step.
    pub fn read_last_step(&self) -> Option<Ts> {
        self.last_step
    }

    /// One step without evidence feeds (map/scenario replay).
    pub fn apply_step(
        &mut self,
        input: &StepInput<'_>,
        policy: &ScenarioPolicy,
        lsm: &LsmPolicy,
    ) -> Result<StepOutput, BookError> {
        self.apply_step_with_evidence(input, &[], policy, lsm)
    }

    /// One step (module doc) with per-symbol evidence feeds for `supporting_evidence[]` /
    /// `conflicting_evidence[]`. `decision_at` equal to the last step → empty output
    /// (idempotent); earlier → error.
    pub fn apply_step_with_evidence(
        &mut self,
        input: &StepInput<'_>,
        evidence: &[SymbolEvidence<'_>],
        policy: &ScenarioPolicy,
        lsm: &LsmPolicy,
    ) -> Result<StepOutput, BookError> {
        policy.validate()?;
        match self.last_step {
            Some(last) if input.decision_at == last => return Ok(StepOutput::default()),
            Some(last) if input.decision_at < last => {
                return Err(input_error("steps advance in decision time"));
            }
            _ => {}
        }
        validate_step(input)?;
        let mut next = self.clone();
        let mut ctx = StepContext {
            input,
            policy,
            lsm,
            out: StepOutput::default(),
            evidence,
            touched: BTreeSet::new(),
        };
        next.apply_fills(&ctx);
        next.apply_campaign_closures(&mut ctx)?;
        next.apply_ttl(&mut ctx)?;
        next.record_firings(input);
        let mut symbols: Vec<&SymbolStep<'_>> = input.symbols.iter().collect();
        symbols.sort_by_key(|step| step.symbol);
        for symbol in &symbols {
            let mismatches = pricing::evaluate_cost_input_mismatches(symbol, input.decision_at);
            ctx.out.diagnostics.extend(mismatches);
        }
        for symbol in &symbols {
            for stf in symbol.stfs {
                next.apply_track_rekeys(&mut ctx, symbol, stf)?;
            }
        }
        for symbol in symbols {
            let mut stfs: Vec<&StfStep<'_>> = symbol.stfs.iter().collect();
            stfs.sort_by_key(|stf| std::cmp::Reverse(stf.views.stf));
            for stf in stfs {
                next.apply_stf_events(&mut ctx, symbol, stf)?;
                next.apply_view_revisions(&mut ctx, symbol, stf)?;
                next.apply_package_reviews(&mut ctx, symbol, stf)?;
            }
        }
        next.apply_arbitration(&mut ctx);
        next.prune(input.decision_at, policy)?;
        next.last_step = Some(input.decision_at);
        *self = next;
        Ok(ctx.out)
    }

    /// Appends a revision: `to = from + 1`, `revised_at = decision_at`.
    pub(crate) fn record_revision(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        card_id: CardId,
        kind: ScenarioRevisionKind,
        cause: RevisionCause,
        change: impl FnOnce(&mut ScenarioCardFields),
    ) -> Result<(), BookError> {
        let entry = self
            .cards
            .get_mut(&card_id)
            .ok_or(input_error("revised card is in the book"))?;
        let from = entry.card.revision;
        let mut fields = entry.card.clone().into_fields();
        change(&mut fields);
        let feed = ctx
            .evidence
            .iter()
            .find(|feed| feed.symbol == fields.symbol);
        if let Some(feed) = feed {
            let key = evidence::CardEvidenceKey {
                kind: fields.kind,
                lo: fields.anchor_zone.lo,
                hi: fields.anchor_zone.hi,
            };
            let (supporting, conflicting) =
                evidence::build_card_evidence(feed, key, ctx.input.decision_at)?;
            fields.supporting_evidence = supporting;
            fields.conflicting_evidence = conflicting;
        }
        fields.revision = crypto_domain::ids::Revision(
            from.0
                .checked_add(1)
                .ok_or(input_error("revision does not overflow"))?,
        );
        fields.revised_at = ctx.input.decision_at;
        let card = ScenarioCard::try_from(fields)?;
        let revision = ScenarioRevision::try_from(ScenarioRevisionFields {
            card_id,
            from,
            to: card.revision,
            kind,
            cause,
        })?;
        entry.card = card.clone();
        ctx.out.revisions.push(RevisionRecord { revision, card });
        Ok(())
    }

    /// The step's evidence feed of `symbol`, if any.
    pub(crate) fn read_evidence_feed<'e>(
        &self,
        ctx: &StepContext<'e, '_>,
        symbol: Symbol,
    ) -> Option<&'e SymbolEvidence<'e>> {
        ctx.evidence.iter().find(|feed| feed.symbol == symbol)
    }

    fn prune(&mut self, decision_at: Ts, policy: &ScenarioPolicy) -> Result<(), BookError> {
        self.cards.retain(|_, entry| entry.is_open());
        let h4 = Tf::H4.fixed_interval().unwrap_or(Dur::DAY);
        // Counted on the 4H interval: a bound for the 15m and 1H windows too.
        let longest = policy
            .ttl_bars
            .h4
            .max(policy.ttl_bars.h1)
            .max(policy.ttl_bars.m15)
            .max(policy.tf_conflict_bars);
        let horizon = h4.checked_mul(i64::from(longest))?;
        let since = decision_at.checked_sub(horizon)?;
        self.firings.retain(|firing| firing.available_at >= since);
        self.seen.retain(|key| key.bar_close_time >= since);
        for keys in self.consumed.values_mut() {
            keys.retain(|_, at| *at >= since);
        }
        self.consumed.retain(|_, keys| !keys.is_empty());
        Ok(())
    }

    fn record_firings(&mut self, input: &StepInput<'_>) {
        for symbol in input.symbols {
            for stf in symbol.stfs {
                for event in stf.events {
                    if let Some(branch) = crate::pairing::event_branch(event.kind) {
                        let firing = BranchFiring {
                            symbol: symbol.symbol,
                            level_id: event.view_id.level_id,
                            stf: event.stf,
                            branch,
                            available_at: event.available_at,
                        };
                        if !self.firings.contains(&firing) {
                            self.firings.push(firing);
                        }
                    }
                }
            }
        }
    }
}

/// PIT and shape checks of a step input.
fn validate_step(input: &StepInput<'_>) -> Result<(), BookError> {
    let mut symbols = BTreeSet::<Symbol>::new();
    for symbol in input.symbols {
        if !symbols.insert(symbol.symbol) {
            return Err(input_error("one entry per symbol"));
        }
        if symbol.tick.0 <= 0 {
            return Err(input_error("tick > 0"));
        }
        let mut stfs = BTreeSet::new();
        for stf in symbol.stfs {
            let views = stf.views;
            if views.symbol != symbol.symbol || views.decision_at > input.decision_at {
                return Err(input_error(
                    "view set of the symbol, built by decision_at (I1)",
                ));
            }
            if !stfs.insert(views.stf) {
                return Err(input_error("one entry per sTF"));
            }
            if stf.trend.is_some_and(|trend| trend.tf != views.stf) {
                return Err(input_error("trend context of the step's sTF"));
            }
            let late_event = stf
                .events
                .iter()
                .any(|event| event.stf != views.stf || event.available_at > input.decision_at);
            if late_event {
                return Err(input_error(
                    "events of the sTF, available by decision_at (I1)",
                ));
            }
        }
    }
    Ok(())
}
