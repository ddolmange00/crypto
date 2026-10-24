//! Decision state of the kernel: authority, capabilities, campaigns with their budget, ledger,
//! protection lines and pinned thesis, working stage orders, pending exits and TACTICAL orders,
//! the effected-intent set and the protection debt book (ARCHITECTURE §6-1 projections; §6-2
//! "활성 카드·캠페인·예약은 … 메모리 projection").
//!
//! The book of cards is the scenario reducer's (`symbol::SymbolLane`); the campaigns read it
//! through `CampaignView` (previous step end state, T137) and write back stage fills only.
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::accounting::CampaignLedger;
use crypto_campaign::approval::SpentIntents;
use crypto_campaign::protection_debt::ProtectionDebtBook;
use crypto_campaign::ratchet::PendingRealtimeStop;
use crypto_campaign::reservation::CampaignBudget;
use crypto_domain::authority::AuthorityState;
use crypto_domain::campaign::{
    CampaignLifecycle, CampaignPin, CampaignView, ExitReason, LayerKind,
};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{CampaignId, CardId, Digest32, LayerId, ReservationId, ViewId};
use crypto_domain::level::EpisodeGeom;
use crypto_domain::num::{Money, Px, Qty, Ts};
use crypto_domain::scenario::{EntryStage, ZoneBand};
use crypto_domain::shadow::{OrderIntent, ProtectionState};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Rank};
use crypto_scenario::book::FillFact;
use crypto_scenario::cards::policy::AlignmentTable;
use crypto_scenario::thesis::PinnedThesis;
use crypto_shadow::limit_policy::WorkingOrder;
use crypto_shadow::protection::{ProtectionBook, StopLineAt};

pub mod decision_snapshot;
pub mod snapshot;

/// The management target the campaign pinned at its first stage (MGMT-02: T1 of the card).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TargetPin {
    pub view_id: ViewId,
    pub zone: ZoneBand,
    pub eps: Px,
}

/// One campaign (one per card, `campaign_id` = `card_id`).
#[derive(Debug, Clone)]
pub struct CampaignState {
    pub campaign_id: CampaignId,
    pub card_id: CardId,
    pub symbol: Symbol,
    pub side: Side,
    pub stf: Tf,
    pub alignment: Alignment,
    pub rank: Rank,
    pub entry_view: ViewId,
    pub pin: CampaignPin,
    /// Changed only after a scenario writer's explicit, validated management revision.
    pub current_management_scenario_revision: crypto_domain::ids::Revision,
    pub planned: Vec<EntryStage>,
    pub r0_plan: Money,
    pub budget: CampaignBudget,
    pub ledger: CampaignLedger,
    /// Episode geometry of the card at the first request (ε, A_pin, mid).
    pub geometry: EpisodeGeom,
    pub target: Option<TargetPin>,
    pub runner_fraction: AlignmentTable<crypto_domain::num::Rate>,
    /// First normal fill instant (`CampaignOpened`). Protection-only native takeovers retain
    /// `None` even with inventory; their separate takeover owner authorizes protection/reduction.
    pub opened_at: Option<Ts>,
    pub protection: Option<ProtectionState>,
    /// ⚠-4 (MGMT-01 R4): the instant protection left PROTECTED (armed PENDING at the first fill,
    /// or turned DEGRADED); `None` while PROTECTED. Set and cleared by
    /// [`CampaignState::record_protection_status`].
    pub unprotected_since: Option<Ts>,
    pub protection_book: Option<ProtectionBook>,
    pub pending_stop: Option<PendingRealtimeStop>,
    pub thesis: Option<PinnedThesis>,
    pub htf_latch: bool,
    pub stages_filled: BTreeSet<EntryStage>,
    pub next_reservation: u64,
    pub closed: Option<ExitReason>,
    /// The step's facts the management evaluation reads (reset every step).
    pub step_facts: CampaignStepFacts,
    /// Margin claims of the granted stages (committed against the equity snapshot).
    pub claims: Vec<crypto_campaign::feasibility::MarginClaim>,
    /// Exact original reservation/layer/approval ownership. None is legacy, never inferred.
    pub margin_sources: Option<super::commitment::GrantedMarginBook>,
    /// Every `E_rt` change since open with its effective time (`ProtectionInput::line_history`;
    /// empty while the opening line stands).
    pub stop_lines: Vec<StopLineAt>,
    /// A BUILD fill the management matrix has not evaluated yet: the fill step's evaluation is
    /// pre-empted by R4 (protection PENDING until the same step's ⑩ re-arm), so the fact carries
    /// to the next evaluation R4 no longer pre-empts (MGMT-04 "첫 체결" TACTICAL row).
    pub fill_unmanaged: bool,
    /// The book has been handed this campaign's closure (`CampaignLifecycle::Closed` view, SC-CORE
    /// "캠페인 CLOSED → CLOSED").
    pub closure_reported: bool,
    /// Management memory the R0~R19 facts read (`campaign::manage::facts`).
    pub mgmt: ManagementMemory,
    /// The entry card as pinned at the first reservation (PYRAMID pricing and allocation read it
    /// after the card left the book, `campaign::entry::pyramid` module docs).
    pub card: crypto_domain::scenario::ScenarioCard,
}

/// What management remembers about a campaign between evaluations (MGMT-01 · MGMT-06 · MGMT-07;
/// `campaign::manage::facts` module docs).
#[derive(Debug, Clone, PartialEq, Default)]
pub struct ManagementMemory {
    /// Last refused explicit scenario change; mandatory protection/reductions remain available.
    pub scenario_change_refusal: Option<String>,
    /// One actual STF observation; expires at the next STF close, including a missing close.
    pub package_stf_proof: Option<PackageStfProof>,
    /// Last owner-bound optional permissions; included in the decision summary digest.
    pub package_permissions: Option<crypto_scenario::bundle::management::ManagementPermissions>,
    pub package_refusal: Option<String>,
    pub package_axis_gates: Option<crypto_scenario::bundle::management_axes::ManagementAxisGates>,
    /// One bounded predecessor from the actual pinned thesis producer, not the live map.
    pub package_close_break: Option<crypto_domain::level::LevelEvent>,
    /// Actual irreversible death proof retained while the common exit waits for a fill.
    pub package_thesis_death: Option<crypto_scenario::thesis::ThesisEmission>,
    pub package_pinned_touch: Option<crypto_domain::level::LevelEvent>,
    pub package_break_void:
        Option<crypto_scenario::bundle::management_event_conditions::PinnedVoidProof>,
    /// One target identity and bounded event chain; replacement/track drift resets the chain.
    pub package_target:
        Option<crypto_scenario::bundle::management_event_conditions::TargetAxisProof>,
    /// HOLD_CHECKPOINT state since the first fill (`crypto_campaign::checkpoint`).
    pub checkpoint: Option<crypto_campaign::checkpoint::CheckpointState>,
    /// Last CONTINUATION_PROOF instant (an sTF close).
    pub last_proof_at: Option<Ts>,
    /// The management target T was reached (TOUCH or beyond) since it was set.
    pub target_reached: bool,
    /// Highest leverage `L*` granted to the campaign's legs (the margin re-check reads it).
    pub leverage: u32,
    /// PROMOTE records (MGMT-06; once per campaign).
    pub promotions: Vec<crypto_domain::campaign::PromotionRecord>,
    /// Management runner alignment: the entry alignment, WITH after PROMOTE.
    pub alignment: Option<Alignment>,
    /// Blocking views between the entry band and T when T was set (R17 "새 blocking"); `None`
    /// until the first evaluation with a T.
    pub blocking_inside: Option<BTreeSet<ViewId>>,
    /// `available_at` of the last higher-TF opposite structure flip R7 read.
    pub htf_flip_seen: Option<Ts>,
    /// PYRAMID ① layer resting/filled after the last T ACCEPT: `(layer, flipped zone)`.
    pub pyramid_retest: Option<(u8, ZoneBand)>,
    /// MGMT-04 BLUE_SKY: the virtual target that replaced an accepted T with no blocking view
    /// beyond it (`manage::changes`); `None` while T is a pinned view or the card's own T1.
    pub blue_sky: Option<BlueSkyTarget>,
    /// D-95: set when the TACTICAL (TP1) filled; drives the break-even and 1R-step E_rt lock.
    pub profit_lock: Option<ProfitLock>,
}

/// D-95 profit lock of a campaign after its TP1 (TACTICAL) fill: the TP1 fill price and the most
/// favourable 1m extreme since (long high, short low), from which the E_rt lock step is read.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProfitLock {
    pub tp1_px: Px,
    pub peak_px: Px,
}

/// MGMT-04 BLUE_SKY virtual target of a campaign (2026-10-14 pre-shadow review L-3): the accepted
/// T's far edge ± the last confirmed card-sTF leg height at the ACCEPT close
/// (`crypto_map::targets::compute_blue_sky`, the card rule). It has no LSM track, so it never
/// emits T events of its own: the TACTICAL rests on it through one APPROACH read at the next
/// evaluation (`approach_due`), and its T1_NEAR_REJECT and "reached" read the mark and sTF bars.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BlueSkyTarget {
    pub px: Px,
    /// The APPROACH that rests the TACTICAL on `px` has not been read by an R11 decision yet.
    pub approach_due: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PackageStfProof {
    pub bar: crypto_domain::bar::BarRef,
    pub swing_observed: bool,
    /// None with swing_observed means no new STF pivot; false observation means missing window.
    pub new_trail_swing: Option<Px>,
    pub pullback: Option<crypto_scenario::bundle::management_conditions::PullbackProof>,
}

/// v61 review #2: the D-57 ① CONFIRMATION carry of a campaign removed before any fill, with the
/// `R0_plan` it was computed from.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PendingCarry {
    pub r0_plan: Money,
    pub carry: Money,
    pub recorded_at: Ts,
}

/// Per-step facts of a campaign (reset at step start).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct CampaignStepFacts {
    pub layer_filled: bool,
    pub realtime_stop_filled: bool,
    /// Historical exposure breached but was below the instrument step; current emergency exit.
    pub unfilled_protection_breach: bool,
    pub tactical_filled: Qty,
    /// BREAK_VOID on the pinned level in this step (`ThesisStep::checkpoint`, L13 · T55).
    pub break_void: bool,
}

impl CampaignState {
    pub fn inventory(&self) -> Qty {
        self.ledger.open_qty()
    }

    pub fn is_open(&self) -> bool {
        self.closed.is_none()
    }

    /// ⚠-4: keeps [`CampaignState::unprotected_since`] in step with a protection status set at
    /// `at` — cleared on PROTECTED, else the first instant it left PROTECTED is kept.
    pub fn record_protection_status(
        &mut self,
        status: crypto_domain::shadow::ProtectionStatus,
        at: Ts,
    ) {
        if status == crypto_domain::shadow::ProtectionStatus::Protected {
            self.unprotected_since = None;
        } else if self.unprotected_since.is_none() {
            self.unprotected_since = Some(at);
        }
    }
}

/// A working risk-increasing order: a BUILD stage or a PYRAMID layer (one order path, MGMT-03).
#[derive(Debug, Clone)]
pub struct StageOrder {
    /// Original native feasibility source, independent of current aggregate margin.
    pub margin_source: Option<super::commitment::GrantedMarginSource>,
    pub order: WorkingOrder,
    /// Committed terminal archive selected by recovery; absent for the active producer.
    pub terminal_source_id: Option<Digest32>,
    /// Economic intent of the admitted capital certificate, distinct from the sealed order hash.
    pub approval_intent_hash: Digest32,
    /// Native receipt prefix already joined to the campaign ledger/budget/debt.
    /// Included in the order's decision digest; never inferred from open inventory after exits.
    pub consumed_fills: usize,
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub kind: LayerKind,
    /// PYRAMID ①: the flipped zone the layer rests in (its retest verdict, MGMT-02).
    pub retest_zone: Option<ZoneBand>,
    pub layer_id: LayerId,
    pub reservation_id: ReservationId,
    pub u_px: Px,
    /// Sweep extreme since posting (T97 input).
    pub sweep_extreme: Px,
    /// The campaign's CANCEL was admitted at ⑩: the next tick cancels (`UpstreamCancel::Exit`).
    pub pending_cancel: bool,
    pub posted_at: Ts,
}

/// An admitted reduce-only exit awaiting the next 1m bar (EXEC-04 "다음 결정의 reduce-only 청산").
#[derive(Debug, Clone)]
pub struct PendingExit {
    pub intent: OrderIntent,
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub qty: Qty,
    pub reason: Option<ExitReason>,
}

/// A resting post-only reduce-only order (TACTICAL / T1_NEAR_REJECT).
#[derive(Debug, Clone)]
pub struct TacticalOrder {
    pub intent: OrderIntent,
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub limit_px: Px,
    pub qty: Qty,
    pub posted_at: Ts,
}

/// Decision state (module docs).
#[derive(Debug, Clone)]
pub struct DecisionState {
    pub authority: AuthorityState,
    pub package_registry: crate::strategy_registry::PackageRegistry,
    pub last_inbox_seq: Option<i64>,
    pub retention_audit: crypto_store::retention::RetentionAuditCursor,
    pub capabilities: BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    pub campaigns: BTreeMap<CampaignId, CampaignState>,
    pub orders: BTreeMap<Digest32, StageOrder>,
    pub exits: Vec<PendingExit>,
    pub tactical: BTreeMap<CampaignId, TacticalOrder>,
    pub spent: SpentIntents,
    pub debt: ProtectionDebtBook,
    /// Trigger consumption and SCOUT arming per symbol (T06 · T18 · T68).
    pub trigger_ledgers: BTreeMap<Symbol, crypto_scenario::trigger::TriggerLedger>,
    /// Stage fills not yet handed to the symbol's book (⑦ reads them at its next book step).
    pub pending_fill_facts: BTreeMap<Symbol, Vec<FillFact>>,
    /// Realized PnL, fees and signed funding of closed campaigns (equity snapshot input).
    pub realized_closed: Money,
    pub fees_closed: Money,
    pub funding_closed: Money,
    /// Last funding settlement instant booked per symbol (`super::funding`; absent = none since
    /// genesis).
    pub funding_settled: BTreeMap<Symbol, Ts>,
    /// At most one latest selection per CORE symbol. Older evidence remains in the ledger.
    pub funding_sources: BTreeMap<Symbol, crypto_domain::funding::FundingSource>,
    pub funding_history: super::funding::FundingHistory,
    /// Campaign accounting holds. Known inventory stays protected; a verified original interval
    /// is reconciled by `funding::release` before this campaign can finalize.
    pub funding_holds: BTreeMap<CampaignId, super::funding::correction::FundingHold>,
    /// Terminal receipts and refused restorations freeze increases of the whole symbol.
    pub terminal_pending: BTreeMap<Digest32, super::takeover::PendingTerminalSource>,
    /// Explicit ownership of protection-only inventory; never reopens a strategy or grant.
    pub protection_takeovers: BTreeMap<CampaignId, super::takeover::ProtectionTakeover>,
    /// Opposite booked inventories await E/I44 reconciliation, even after net becomes zero.
    pub opposite_holds: BTreeSet<Symbol>,
    /// v61 review #2: D-57 ① carries of campaigns removed before any fill, per card, until the
    /// card's CONFIRMATION opens the campaign again or the card leaves the book.
    pub pending_carry: BTreeMap<CardId, PendingCarry>,
    /// v61 review #7b: the minute each open card's current D-61 arbitration refusal began (the
    /// funnel counts a refusal once per episode).
    pub arbitration_refused: BTreeMap<CardId, Ts>,
    /// D-58 ② broken-level bans (`super::level_ban`; empty while `entry.broken_level_ban` is off).
    pub level_bans: super::level_ban::LevelBanBook,
    pub(crate) funding_releases:
        BTreeMap<CampaignId, super::funding::release::VerifiedFundingInterval>,
    pub last_decision_at: Option<Ts>,
}

impl DecisionState {
    pub fn genesis(genesis_at: Ts) -> DecisionState {
        DecisionState {
            authority: AuthorityState::genesis(genesis_at),
            package_registry: crate::strategy_registry::PackageRegistry::default(),
            last_inbox_seq: None,
            retention_audit: crypto_store::retention::RetentionAuditCursor::default(),
            capabilities: BTreeMap::new(),
            campaigns: BTreeMap::new(),
            orders: BTreeMap::new(),
            exits: Vec::new(),
            tactical: BTreeMap::new(),
            spent: SpentIntents::new(),
            debt: ProtectionDebtBook::new(),
            trigger_ledgers: BTreeMap::new(),
            pending_fill_facts: BTreeMap::new(),
            realized_closed: Money(0),
            fees_closed: Money(0),
            funding_closed: Money(0),
            funding_settled: BTreeMap::new(),
            funding_sources: BTreeMap::new(),
            funding_history: super::funding::FundingHistory::default(),
            funding_holds: BTreeMap::new(),
            terminal_pending: BTreeMap::new(),
            protection_takeovers: BTreeMap::new(),
            opposite_holds: BTreeSet::new(),
            pending_carry: BTreeMap::new(),
            arbitration_refused: BTreeMap::new(),
            level_bans: super::level_ban::LevelBanBook::default(),
            funding_releases: BTreeMap::new(),
            last_decision_at: None,
        }
    }

    pub(crate) fn has_funding_hold(&self, symbol: Symbol) -> bool {
        self.funding_holds
            .values()
            .any(|hold| hold.symbol == symbol)
    }

    pub fn has_terminal_source_pending(&self, symbol: Symbol) -> bool {
        self.has_funding_hold(symbol)
            || self
                .terminal_pending
                .values()
                .any(|pending| pending.symbol == symbol)
            || self.opposite_holds.contains(&symbol)
            || self.protection_takeovers.keys().any(|id| {
                self.campaigns
                    .get(id)
                    .is_some_and(|c| c.symbol == symbol && c.inventory().0 > 0)
            })
            || self
                .orders
                .values()
                .any(|o| o.symbol == symbol && o.consumed_fills < o.order.fills().len())
    }

    /// `CampaignView`s of every symbol (T137: views only) in id order: the open campaigns, and a
    /// closed one as `CLOSED` until a book step of its symbol has read it.
    pub fn build_campaign_views(&self) -> BTreeMap<Symbol, Vec<CampaignView>> {
        let mut views: BTreeMap<Symbol, Vec<CampaignView>> = BTreeMap::new();
        for campaign in self.campaigns.values().filter(|c| {
            !self.protection_takeovers.contains_key(&c.campaign_id)
                && (c.is_open() || !c.closure_reported)
        }) {
            let lifecycle = match (campaign.is_open(), campaign.opened_at) {
                (false, _) => CampaignLifecycle::Closed,
                (true, Some(_)) => CampaignLifecycle::Open,
                (true, None) => CampaignLifecycle::Working,
            };
            views
                .entry(campaign.symbol)
                .or_default()
                .push(CampaignView {
                    campaign_id: campaign.campaign_id,
                    symbol: campaign.symbol,
                    side: campaign.side,
                    lifecycle,
                    entry_card_pin: campaign.pin.clone(),
                    entry_view: campaign.entry_view,
                    target_view: campaign
                        .target
                        .map_or(campaign.entry_view, |target| target.view_id),
                    layer_count: u32::try_from(campaign.stages_filled.len()).unwrap_or(u32::MAX),
                    total_qty: campaign.inventory(),
                });
        }
        views
    }

    /// The closed campaigns of `symbol` handed to its book in `views` are reported.
    pub fn record_closures_reported(
        &mut self,
        symbol: Symbol,
        views: &BTreeMap<Symbol, Vec<CampaignView>>,
    ) {
        for view in views.get(&symbol).into_iter().flatten() {
            if view.lifecycle == CampaignLifecycle::Closed
                && let Some(c) = self.campaigns.get_mut(&view.campaign_id)
            {
                c.closure_reported = true;
            }
        }
    }

    /// Removes a campaign that never filled (no inventory, no order, no takeover). A D-57 ①
    /// CONFIRMATION carry it held is kept per card with its `R0_plan` (v61 review #2): the card's
    /// CONFIRMATION opens the campaign again at the same `R0_plan` (the score tier applied once, at
    /// the first opening) and re-seeds the carry. At most `cap` carries, the oldest dropped.
    pub fn remove_unfilled_campaign(
        &mut self,
        campaign_id: CampaignId,
        at: Ts,
        cap: usize,
    ) {
        let Some(campaign) = self.campaigns.remove(&campaign_id) else {
            return;
        };
        let carry = campaign.budget.stage_carry(EntryStage::Confirmation);
        if carry.0 <= 0 {
            return;
        }
        self.pending_carry.insert(
            campaign.card_id,
            PendingCarry {
                r0_plan: campaign.r0_plan,
                carry,
                recorded_at: at,
            },
        );
        while self.pending_carry.len() > cap {
            let Some(oldest) = self
                .pending_carry
                .iter()
                .min_by_key(|(card, pending)| (pending.recorded_at, **card))
                .map(|(card, _)| *card)
            else {
                break;
            };
            self.pending_carry.remove(&oldest);
        }
    }

    /// Open campaign of `card_id`, if any.
    pub fn campaign_of_card(&self, card_id: CardId) -> Option<&CampaignState> {
        self.campaigns.get(&CampaignId(card_id.0))
    }

    /// Canonical digest input of the decision state (recovery cross-check, checkpoint body):
    /// every decision input the next step reads — authority, campaigns with their lines, pending
    /// `E_rt`, protection book, budget and ledger, working orders, pending exits and TACTICAL,
    /// the effected-intent set, the protection debt, the trigger ledgers and the stage fills not
    /// yet handed to a book. Owner objects without a serde form enter as the digest of their
    /// `Debug` form (BTree-ordered, no hash maps: deterministic for one binary, which the RunKey's
    /// engine version pins).
    pub fn build_summary(&self) -> DecisionSummary {
        DecisionSummary {
            kill_epoch: self.authority.kill_epoch,
            mode: format!("{:?}", self.authority.mode),
            last_inbox_seq: self.last_inbox_seq,
            package_registry: (!self.package_registry.is_pristine())
                .then(|| self.package_registry.journal().clone()),
            campaigns: self.campaigns.values().map(summarize_campaign).collect(),
            orders: self.orders.keys().map(Digest32::to_hex).collect(),
            orders_digest: debug_digest(&self.orders.values().collect::<Vec<_>>()),
            exits: self.exits.len() as u64,
            exits_digest: debug_digest(&self.exits),
            tactical: self.tactical.keys().copied().collect(),
            tactical_digest: debug_digest(&self.tactical),
            spent_digest: debug_digest(&self.spent),
            debt_digest: debug_digest(&self.debt),
            trigger_ledgers_digest: debug_digest(&self.trigger_ledgers),
            pending_fill_facts: self
                .pending_fill_facts
                .iter()
                .flat_map(|(symbol, facts)| {
                    facts
                        .iter()
                        .map(move |f| (*symbol, f.card_id, f.stage, f.at.0))
                })
                .collect(),
            realized_closed_e16: self.realized_closed.0.to_string(),
            fees_closed_e16: self.fees_closed.0.to_string(),
            funding_closed_e16: self.funding_closed.0.to_string(),
            funding_settled: self
                .funding_settled
                .iter()
                .map(|(symbol, at)| (*symbol, at.0))
                .collect(),
            funding_sources: self.funding_sources.values().cloned().collect(),
            funding_history_digest: debug_digest(&self.funding_history),
            funding_holds: self.funding_holds.clone(),
            terminal_pending: self.terminal_pending.clone(),
            protection_takeovers: self.protection_takeovers.clone(),
            opposite_holds: self.opposite_holds.clone(),
            pending_carry: self.pending_carry.clone(),
            arbitration_refused: self.arbitration_refused.clone(),
            level_bans: self.level_bans.capture_snapshot(),
            funding_releases_digest: (!self.funding_releases.is_empty())
                .then(|| debug_digest(&self.funding_releases)),
        }
    }
}

/// `tagged_hash` of the `Debug` form of `value` (`DecisionState::build_summary` docs).
fn debug_digest<T: std::fmt::Debug + ?Sized>(value: &T) -> String {
    let text = format!("{value:?}");
    Digest32(crypto_domain::canonical::tagged_hash(
        SUMMARY_DEBUG_TAG,
        text.as_bytes(),
    ))
    .to_hex()
}

/// Hash tag of a `Debug`-form summary digest.
pub const SUMMARY_DEBUG_TAG: &str = "crypto.v3.DecisionSummaryDebug.v1";

fn summarize_campaign(c: &CampaignState) -> CampaignSummary {
    CampaignSummary {
        campaign_id: c.campaign_id,
        current_management_scenario_revision: c.current_management_scenario_revision,
        inventory_e8: c.inventory().0,
        realtime_stop_e8: c.protection.map(|p| p.realtime_stop.px.0),
        realtime_version: c.protection.map(|p| p.realtime_stop.version),
        close_stop_e8: c.protection.and_then(|p| p.close_stop.map(|s| s.px.0)),
        protection_status: c.protection.map(|p| format!("{:?}", p.status)),
        pending_stop: c
            .pending_stop
            .map(|p| (p.px.0, p.expected_version, p.effective_from.0)),
        stop_lines: c
            .stop_lines
            .iter()
            .map(|l| (l.effective_from.0, l.line.px.0, l.line.version))
            .collect(),
        stages_filled: c.stages_filled.iter().copied().collect(),
        closed: c.closed.map(|reason| format!("{reason:?}")),
        objects_digest: debug_digest(&(
            &c.pin,
            &c.budget,
            &c.ledger,
            &c.protection_book,
            &c.claims,
            &c.margin_sources,
            &c.thesis,
            (c.htf_latch, c.next_reservation, c.opened_at, &c.target),
            (c.fill_unmanaged, c.closure_reported),
            &c.mgmt,
        )),
    }
}

/// Serializable summary of the decision state (module docs of `crate::recovery`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct DecisionSummary {
    pub kill_epoch: u64,
    pub mode: String,
    pub last_inbox_seq: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub package_registry: Option<crate::strategy_registry::RegistryJournal>,
    pub campaigns: Vec<CampaignSummary>,
    pub orders: Vec<String>,
    pub orders_digest: String,
    pub exits: u64,
    pub exits_digest: String,
    pub tactical: Vec<CampaignId>,
    pub tactical_digest: String,
    pub spent_digest: String,
    pub debt_digest: String,
    pub trigger_ledgers_digest: String,
    /// `(symbol, card, stage, at_us)` of the fills not yet handed to a book.
    pub pending_fill_facts: Vec<(Symbol, CardId, EntryStage, i64)>,
    pub realized_closed_e16: String,
    pub fees_closed_e16: String,
    pub funding_closed_e16: String,
    /// `(symbol, funding_time_us)` of the last settlement booked per symbol.
    pub funding_settled: Vec<(Symbol, i64)>,
    #[serde(default)]
    pub funding_sources: Vec<crypto_domain::funding::FundingSource>,
    #[serde(default)]
    pub funding_history_digest: String,
    #[serde(default)]
    pub funding_holds: BTreeMap<CampaignId, super::funding::correction::FundingHold>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub terminal_pending: BTreeMap<Digest32, super::takeover::PendingTerminalSource>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub protection_takeovers: BTreeMap<CampaignId, super::takeover::ProtectionTakeover>,
    #[serde(default, skip_serializing_if = "BTreeSet::is_empty")]
    pub opposite_holds: BTreeSet<Symbol>,
    /// v61 review #2 pending carries; absent while empty.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub pending_carry: BTreeMap<CardId, PendingCarry>,
    /// v61 review #7b refusal episodes; absent while empty.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub arbitration_refused: BTreeMap<CardId, Ts>,
    /// D-58 ② bans in key order; absent while empty (the v59/v60 arm writes none).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub level_bans: Vec<(super::level_ban::LevelBanKey, super::level_ban::LevelBan)>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub funding_releases_digest: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct CampaignSummary {
    pub campaign_id: CampaignId,
    pub current_management_scenario_revision: crypto_domain::ids::Revision,
    pub inventory_e8: i64,
    pub realtime_stop_e8: Option<i64>,
    pub realtime_version: Option<u64>,
    pub close_stop_e8: Option<i64>,
    pub protection_status: Option<String>,
    /// `(px_e8, expected_version, effective_from_us)`.
    pub pending_stop: Option<(i64, u64, i64)>,
    /// `(effective_from_us, px_e8, version)` per `E_rt` change.
    pub stop_lines: Vec<(i64, i64, u64)>,
    pub stages_filled: Vec<EntryStage>,
    pub closed: Option<String>,
    /// Budget, campaign ledger, protection book, margin claims, thesis and bookkeeping (`Debug`).
    pub objects_digest: String,
}
