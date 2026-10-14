//! `protection_eval`: the resident `E_rt` stop model over mark 1m minutes (STRATEGY §6 MGMT-05 ·
//! §9 EXEC-00 4 · 5 · 6-5 · EXEC-04; T47 T82 T129 T130). Pure, integer only. No IO.
//!
//! Per campaign, a [`ProtectionBook`] remembers the minutes not yet final. Each call at
//! `decision_at` (runtime step ③, a 1m boundary):
//! 1. merges the reported `E_rt` line history ([`super::lines`]) and registers every minute that
//!    closed by `decision_at`; each minute is judged with the line in force at that minute (its
//!    close), so a recovered backlog reads its historical line (T47 live = replay);
//! 2. walks the pending minutes in order:
//!    - an unjudged minute is judged with its basis ([`super::mark::assess_minute`]); a breach
//!      fills the whole reduce-only inventory at `min(E_rt, open) − slip` (long; short mirrored),
//!      taker fee, `late` when judged after the minute's own boundary; a minute with no source
//!      stops the walk (later minutes wait: the backlog is judged in minute order so a recovered
//!      run equals the replay, T47) and is reported `MARK_UNAVAILABLE` once past close +
//!      `late_window`;
//!    - a minute judged without a breach by S1 / S2 / S4 stays provisional until close +
//!      `late_window`: an S3 bar received in that window that shows the breach fills `_LATE` at the
//!      price read from S3 (EXEC-00 5);
//! 3. a stop version fills at most once: the fill key is `(campaign, stop_version)` (the fill's
//!    `intent_hash`), and a version in [`ProtectionBook::filled_versions`] never fills again (T129
//!    "재체결 0");
//! 4. the unjudged backlog is bounded by `ProtectionPolicy::max_backlog_minutes`: the oldest
//!    unjudged minutes beyond it are evicted and surfaced as a [`BacklogEviction`] (the runtime
//!    marks protection DEGRADED and alerts; evicted minutes are never judged).
//!
//! The evaluator reads domain contract objects only (ARCHITECTURE §1-4: no campaign, scenario or
//! map import; `arch_kernel_purity.rs`). Its fill is booked by the runtime through the campaign
//! ledger as a protection-stop reduce (`ReduceCause::ProtectionStop`), which consumes protection
//! coverage (`ProtectionDebtBook::record_protection_fill`); a same-boundary close rule then meets
//! zero inventory and is a no-op (T130, effect gate).
//!
//! Decisions (canon silent):
//! - The domain `FillArm` has no stop arm; a protection fill carries `TradeThrough` (MGMT-05
//!   "관통") and is recognised by its intent tag [`PROTECTION_FILL_TAG`].
//! - A fill is stamped at the close of the breached minute (economic time, equal in live and
//!   replay); `late` marks a judgement after that minute's boundary.
//! - A book opens at the minute of the campaign's first fill (the fill model stamps fills at bar
//!   close, so the protected minute is the one containing the fill).
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::ids::{CampaignId, Digest32, canonical_digest};
use crypto_domain::num::{Dur, NumError, Px, Qty, Ts};
use crypto_domain::shadow::{FillArm, ProtectionState, ShadowFill, ShadowFillFields, StopLine};

use super::lines::{LineHistoryError, StopLineAt, StopLineHistory};
use super::mark::{
    JudgeBasis, MarkMinute, MinuteReadiness, ProtectionPolicy, assess_minute, evaluate_basis_breach,
};
use crate::costs::{
    CostError, Liquidity, ShadowFeeSchedule, TradeDirection, apply_adverse_slip, compute_fill_fee,
};

mod snapshot;

/// Hash tag of a protection fill key `(campaign_id, stop_version)`.
pub const PROTECTION_FILL_TAG: &str = "crypto.v3.ProtectionFill.v1";

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ProtectionError {
    #[error("book of campaign {book:?} evaluated with the state of {state:?}")]
    CampaignMismatch { book: CampaignId, state: CampaignId },
    #[error("minute {0:?} is not on the 1m grid")]
    OffGrid(Ts),
    #[error("mark minute keyed {key:?} carries open_time {open_time:?}")]
    MinuteKeyMismatch { key: Ts, open_time: Ts },
    #[error("mark minute {0:?} has a malformed bar")]
    MalformedMark(Ts),
    #[error("inventory must not be negative")]
    NegativeInventory,
    #[error(
        "surviving inventory history is unordered, future, negative or differs from current inventory"
    )]
    MalformedInventoryHistory,
    #[error(transparent)]
    LineHistory(#[from] LineHistoryError),
    /// The state's `E_rt` is not the latest reported line (its effective time is unknown).
    #[error("state E_rt {state:?} is not the latest known line {known:?}")]
    StopLineUnknown { state: StopLine, known: StopLine },
    #[error("minute {0:?} has no protection line")]
    NoLine(Ts),
    #[error(transparent)]
    Contract(#[from] crypto_domain::error::ContractError),
    #[error(transparent)]
    Cost(#[from] CostError),
    #[error(transparent)]
    Num(#[from] NumError),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct PendingMinute {
    /// Judged without a breach by a non-S3 basis, awaiting the S3 window.
    provisional: Option<JudgeBasis>,
    unavailable_reported: bool,
}

/// Evaluation memory of one campaign's protection (module doc).
#[derive(Clone, PartialEq, Eq)]
pub struct ProtectionBook {
    campaign_id: CampaignId,
    next_minute: Ts,
    pending: BTreeMap<Ts, PendingMinute>,
    filled_versions: BTreeSet<u64>,
    lines: StopLineHistory,
    /// Close of the latest minute judged (line history up to it cannot change).
    judged_through: Option<Ts>,
    evicted_minutes: u64,
    quote_fills: BTreeMap<u64, Ts>,
}

// Existing accounting digests include Debug output. Preserve its exact old form
// for books without current-quote fills.
impl std::fmt::Debug for ProtectionBook {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let mut book = f.debug_struct("ProtectionBook");
        book.field("campaign_id", &self.campaign_id)
            .field("next_minute", &self.next_minute)
            .field("pending", &self.pending)
            .field("filled_versions", &self.filled_versions)
            .field("lines", &self.lines)
            .field("judged_through", &self.judged_through)
            .field("evicted_minutes", &self.evicted_minutes);
        if !self.quote_fills.is_empty() {
            book.field("quote_fills", &self.quote_fills);
        }
        book.finish()
    }
}

impl ProtectionBook {
    /// Book of `campaign_id` whose first protected minute opens at `first_minute`, protected by
    /// `initial_line` from that minute on.
    pub fn open(
        campaign_id: CampaignId,
        first_minute: Ts,
        initial_line: StopLine,
    ) -> Result<ProtectionBook, ProtectionError> {
        if first_minute.0.rem_euclid(Dur::MINUTE.0) != 0 {
            return Err(ProtectionError::OffGrid(first_minute));
        }
        Ok(ProtectionBook {
            campaign_id,
            next_minute: first_minute,
            pending: BTreeMap::new(),
            filled_versions: BTreeSet::new(),
            lines: StopLineHistory::new(StopLineAt {
                effective_from: first_minute,
                line: initial_line,
            }),
            judged_through: None,
            evicted_minutes: 0,
            quote_fills: BTreeMap::new(),
        })
    }

    pub fn campaign_id(&self) -> CampaignId {
        self.campaign_id
    }

    /// Earliest minute that can still produce a stop, including provisional S3 re-evaluation.
    pub fn earliest_unsettled_minute(&self) -> Ts {
        self.pending
            .first_key_value()
            .map_or(self.next_minute, |(at, _)| *at)
    }

    /// Stop versions that already filled.
    pub fn filled_versions(&self) -> &BTreeSet<u64> {
        &self.filled_versions
    }

    /// Observe a current public mark independently of historical minute readiness.
    /// The original stop-version key remains the sole fill identity.
    #[allow(clippy::too_many_arguments)]
    pub fn evaluate_current_mark(
        &mut self,
        state: &ProtectionState,
        line_history: &[StopLineAt],
        mark: Px,
        inventory: Qty,
        at: Ts,
        qty_step: Qty,
        tick: Px,
        slip: Px,
        fees: &ShadowFeeSchedule,
        basis: JudgeBasis,
    ) -> Result<Option<ProtectionFill>, ProtectionError> {
        if state.campaign_id != self.campaign_id {
            return Err(ProtectionError::CampaignMismatch {
                book: self.campaign_id,
                state: state.campaign_id,
            });
        }
        if mark.0 <= 0 || inventory.0 < 0 {
            return Err(ProtectionError::MalformedMark(at));
        }
        self.lines.merge(line_history, self.judged_through, at)?;
        let known = self.lines.current().line;
        if known != state.realtime_stop {
            return Err(ProtectionError::StopLineUnknown {
                state: state.realtime_stop,
                known,
            });
        }
        let stop = state.realtime_stop;
        let breached = match state.side {
            crypto_domain::symbol::Side::Long => mark <= stop.px,
            crypto_domain::symbol::Side::Short => mark >= stop.px,
        };
        if !breached || inventory.0 == 0 || self.filled_versions.contains(&stop.version) {
            return Ok(None);
        }
        let qty = crypto_domain::num::floor_to_step(inventory, qty_step)?;
        if qty.0 == 0 {
            return Ok(None);
        }
        // M-5 (2026-10-14 pre-shadow review): the caller's exit slip (the replay `exec.slip`),
        // not one tick.
        let px = apply_adverse_slip(mark, slip, TradeDirection::of(state.side, true), tick)?;
        let fill = ShadowFill::try_from(ShadowFillFields {
            intent_hash: compute_protection_fill_key(self.campaign_id, stop.version)?,
            qty,
            px,
            fee: compute_fill_fee(px, qty, Liquidity::Taker, fees)?,
            arm: FillArm::TradeThrough,
            filled_at: at,
            late: false,
        })?;
        self.filled_versions.insert(stop.version);
        self.quote_fills.insert(stop.version, at);
        Ok(Some(ProtectionFill {
            fill,
            campaign_id: self.campaign_id,
            stop,
            minute_open: Ts(at.0.div_euclid(Dur::MINUTE.0) * Dur::MINUTE.0),
            basis,
            beyond_stop: mark != stop.px,
        }))
    }

    /// The `E_rt` lines known to the book.
    pub fn lines(&self) -> &StopLineHistory {
        &self.lines
    }

    /// Minutes evicted from the backlog so far (protection DEGRADED while > 0).
    pub fn evicted_minutes(&self) -> u64 {
        self.evicted_minutes
    }

    /// Minutes registered but not yet judged (the backlog).
    pub fn unjudged(&self) -> usize {
        self.pending
            .values()
            .filter(|minute| minute.provisional.is_none())
            .count()
    }
}

/// Inputs of one evaluation.
#[derive(Debug, Clone, Copy)]
pub struct ProtectionInput<'a> {
    pub state: &'a ProtectionState,
    /// `E_rt` lines with their effective times (all or a suffix; versions the book knows are
    /// checked, newer ones appended). The latest must be `state.realtime_stop`.
    pub line_history: &'a [StopLineAt],
    /// Reduce-only inventory of the campaign, fills of the closed minute included (T10).
    pub inventory: Qty,
    /// Cumulative quantities of surviving entry cohorts. A historical minute may only stop
    /// units that entered by its close and have not already been reduced on arrival.
    pub inventory_history: &'a BTreeMap<Ts, Qty>,
    /// Venue quantity quantum; cohort allocations may be fractions of the tradable step.
    pub qty_step: Qty,
    /// Mark minutes of the symbol received so far, by open time.
    pub marks: &'a BTreeMap<Ts, MarkMinute>,
    pub decision_at: Ts,
    /// `exec.slip` (pessimistic arm), price units.
    pub slip: Px,
    pub tick: Px,
    pub fees: &'a ShadowFeeSchedule,
}

/// The `E_rt` stop fill.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectionFill {
    pub fill: ShadowFill,
    pub campaign_id: CampaignId,
    pub stop: StopLine,
    pub minute_open: Ts,
    pub basis: JudgeBasis,
    /// Filled beyond `E_rt` by a gap (`PROTECTION_SLIPPAGE_EXCESS` input, T46).
    pub beyond_stop: bool,
}

/// Result of one evaluation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProtectionEval {
    pub book: ProtectionBook,
    pub fill: Option<ProtectionFill>,
    /// Positive old exposure below one tradable unit: no past fill is fabricated; runtime
    /// requests a common emergency reduction of the actual current inventory instead.
    pub unfilled_breach: Option<ProtectionBreach>,
    /// Minutes newly `MARK_UNAVAILABLE` (open times).
    pub unavailable: Vec<Ts>,
    /// Unjudged minutes evicted by this evaluation.
    pub evicted: Option<BacklogEviction>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectionBreach {
    pub minute_open: Ts,
    pub stop: StopLine,
    pub eligible_qty: Qty,
}

/// Contiguous unjudged minutes dropped from the backlog (never judged).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BacklogEviction {
    pub first_open: Ts,
    pub last_open: Ts,
    pub minutes: u64,
}

/// Fill key digest of `(campaign, stop_version)`.
pub fn compute_protection_fill_key(
    campaign_id: CampaignId,
    stop_version: u64,
) -> Result<Digest32, ProtectionError> {
    Ok(canonical_digest(
        PROTECTION_FILL_TAG,
        &(campaign_id, stop_version),
    )?)
}

struct Walk<'a> {
    input: &'a ProtectionInput<'a>,
    policy: &'a ProtectionPolicy,
    book: ProtectionBook,
    inventory: Qty,
    fill: Option<ProtectionFill>,
    unfilled_breach: Option<ProtectionBreach>,
    unavailable: Vec<Ts>,
    evicted: Option<BacklogEviction>,
}

impl Walk<'_> {
    fn record_eviction(&mut self, open: Ts) {
        self.book.evicted_minutes = self.book.evicted_minutes.saturating_add(1);
        self.evicted = Some(match self.evicted {
            Some(eviction) => BacklogEviction {
                last_open: open,
                minutes: eviction.minutes.saturating_add(1),
                ..eviction
            },
            None => BacklogEviction {
                first_open: open,
                last_open: open,
                minutes: 1,
            },
        });
    }

    /// Registers the minutes closed by `decision_at`, evicting the oldest unjudged ones beyond
    /// `max_backlog_minutes` (the unjudged minutes are the contiguous tail of `pending`, and the
    /// new minutes follow them).
    fn register(&mut self) -> Result<(), ProtectionError> {
        let span = self
            .input
            .decision_at
            .duration_since(self.book.next_minute)?;
        let new = u64::try_from(span.0.div_euclid(Dur::MINUTE.0)).unwrap_or(0);
        let unjudged = u64::try_from(self.book.unjudged()).unwrap_or(u64::MAX);
        let limit = u64::from(self.policy.max_backlog_minutes);
        let mut evict = unjudged.saturating_add(new).saturating_sub(limit);
        let old: Vec<Ts> = self
            .book
            .pending
            .iter()
            .filter(|(_, minute)| minute.provisional.is_none())
            .map(|(open, _)| *open)
            .collect();
        for open in old {
            if evict == 0 {
                break;
            }
            self.book.pending.remove(&open);
            self.record_eviction(open);
            evict -= 1;
        }
        for _ in 0..new {
            let open = self.book.next_minute;
            if evict > 0 {
                self.record_eviction(open);
                evict -= 1;
            } else {
                self.book.pending.insert(
                    open,
                    PendingMinute {
                        provisional: None,
                        unavailable_reported: false,
                    },
                );
            }
            self.book.next_minute = open.checked_add(Dur::MINUTE)?;
        }
        Ok(())
    }

    /// Fills the inventory on `minute` read with `basis` if it breaches the line in force at that
    /// minute; returns whether it breached.
    fn try_fill(
        &mut self,
        open: Ts,
        minute: &MarkMinute,
        basis: JudgeBasis,
        late: bool,
    ) -> Result<bool, ProtectionError> {
        let side = self.input.state.side;
        let close = open.checked_add(Dur::MINUTE)?;
        let stop = self
            .book
            .lines
            .line_at(close)
            .ok_or(ProtectionError::NoLine(open))?;
        let Some(breach) = evaluate_basis_breach(side, stop.px, minute, basis) else {
            return Ok(false);
        };
        if self.inventory.0 == 0 || self.book.filled_versions.contains(&stop.version) {
            return Ok(true);
        }
        let direction = TradeDirection::of(side, true);
        let px = apply_adverse_slip(breach.px, self.input.slip, direction, self.input.tick)?;
        let eligible = self
            .input
            .inventory_history
            .range(..=close)
            .next_back()
            .map_or(Qty(0), |(_, qty)| *qty);
        let eligible = self.inventory.min(eligible);
        if eligible.0 == 0 {
            return Ok(false);
        }
        let qty = crypto_domain::num::floor_to_step(eligible, self.input.qty_step)?;
        if qty.0 == 0 {
            self.unfilled_breach = Some(ProtectionBreach {
                minute_open: open,
                stop,
                eligible_qty: eligible,
            });
            return Ok(true);
        }
        let fill = ShadowFill::try_from(ShadowFillFields {
            intent_hash: compute_protection_fill_key(self.book.campaign_id, stop.version)?,
            qty,
            px,
            fee: compute_fill_fee(px, qty, Liquidity::Taker, self.input.fees)?,
            arm: FillArm::TradeThrough,
            filled_at: close,
            late,
        })?;
        self.book.filled_versions.insert(stop.version);
        self.inventory = self.inventory.checked_sub(qty)?;
        self.fill = Some(ProtectionFill {
            fill,
            campaign_id: self.book.campaign_id,
            stop,
            minute_open: open,
            basis,
            beyond_stop: breach.beyond_stop,
        });
        Ok(true)
    }

    /// A provisional minute: the S3 retro check inside close + `late_window`.
    fn visit_provisional(&mut self, open: Ts, window_end: Ts) -> Result<(), ProtectionError> {
        let official = self.input.marks.get(&open).filter(|minute| {
            minute
                .official
                .is_some_and(|official| official.received_at <= window_end)
        });
        let breached = match official {
            Some(minute) => self.try_fill(open, minute, JudgeBasis::MarkOfficial, true)?,
            None => false,
        };
        if breached || self.input.decision_at >= window_end {
            self.book.pending.remove(&open);
        }
        Ok(())
    }

    /// One pending minute; returns `false` when the walk must stop (no source yet).
    fn visit(&mut self, open: Ts, pending: PendingMinute) -> Result<bool, ProtectionError> {
        let close = open.checked_add(Dur::MINUTE)?;
        let window_end = close.checked_add(self.policy.late_window)?;
        if pending.provisional.is_some() {
            self.visit_provisional(open, window_end)?;
            return Ok(true);
        }
        let decision_at = self.input.decision_at;
        let minute = self.input.marks.get(&open);
        match (
            assess_minute(minute, open, decision_at, self.policy)?,
            minute,
        ) {
            (MinuteReadiness::Judgeable(basis), Some(minute)) => {
                let breached = self.try_fill(open, minute, basis, decision_at > close)?;
                let judged = self.book.judged_through.map_or(close, |j| j.max(close));
                self.book.judged_through = Some(judged);
                let final_now =
                    breached || basis == JudgeBasis::MarkOfficial || decision_at >= window_end;
                if final_now {
                    self.book.pending.remove(&open);
                } else if let Some(entry) = self.book.pending.get_mut(&open) {
                    entry.provisional = Some(basis);
                }
                Ok(true)
            }
            (MinuteReadiness::Unavailable, _) => {
                self.record_unavailable(open);
                Ok(false)
            }
            _ => Ok(false),
        }
    }

    fn record_unavailable(&mut self, open: Ts) {
        if let Some(entry) = self.book.pending.get_mut(&open)
            && !entry.unavailable_reported
        {
            entry.unavailable_reported = true;
            self.unavailable.push(open);
        }
    }

    /// A minute behind the walk's stop: only its `MARK_UNAVAILABLE` state is reported (judging
    /// waits for the earlier minutes).
    fn report_unavailable(&mut self, open: Ts) -> Result<(), ProtectionError> {
        let minute = self.input.marks.get(&open);
        if assess_minute(minute, open, self.input.decision_at, self.policy)?
            == MinuteReadiness::Unavailable
        {
            self.record_unavailable(open);
        }
        Ok(())
    }
}

fn validate_input(
    book: &ProtectionBook,
    input: &ProtectionInput<'_>,
) -> Result<(), ProtectionError> {
    if input.state.campaign_id != book.campaign_id {
        return Err(ProtectionError::CampaignMismatch {
            book: book.campaign_id,
            state: input.state.campaign_id,
        });
    }
    if input.inventory.0 < 0 {
        return Err(ProtectionError::NegativeInventory);
    }
    if input.qty_step.0 <= 0 {
        return Err(ProtectionError::Num(NumError::NotPositive {
            what: "quantity step",
        }));
    }
    let mut previous = Qty(0);
    for (at, qty) in input.inventory_history {
        if *at > input.decision_at || *qty < previous || qty.0 < 0 {
            return Err(ProtectionError::MalformedInventoryHistory);
        }
        previous = *qty;
    }
    if previous != input.inventory {
        return Err(ProtectionError::MalformedInventoryHistory);
    }
    for (key, minute) in input.marks {
        if minute.open_time != *key {
            return Err(ProtectionError::MinuteKeyMismatch {
                key: *key,
                open_time: minute.open_time,
            });
        }
        if key.0.rem_euclid(Dur::MINUTE.0) != 0 {
            return Err(ProtectionError::OffGrid(*key));
        }
        if !minute.is_well_formed() {
            return Err(ProtectionError::MalformedMark(*key));
        }
    }
    Ok(())
}

/// Merges the reported lines; the state's `E_rt` must then be the latest known line.
fn merge_lines(
    book: &mut ProtectionBook,
    input: &ProtectionInput<'_>,
) -> Result<(), ProtectionError> {
    book.lines
        .merge(input.line_history, book.judged_through, input.decision_at)?;
    let known = book.lines.current().line;
    if known != input.state.realtime_stop {
        return Err(ProtectionError::StopLineUnknown {
            state: input.state.realtime_stop,
            known,
        });
    }
    Ok(())
}

/// Runtime step ③ for one campaign (module doc): the next book, the stop fill if any, the
/// minutes newly `MARK_UNAVAILABLE` and any backlog eviction.
pub fn protection_eval(
    book: &ProtectionBook,
    input: &ProtectionInput<'_>,
    policy: &ProtectionPolicy,
) -> Result<ProtectionEval, ProtectionError> {
    validate_input(book, input)?;
    let mut book = book.clone();
    merge_lines(&mut book, input)?;
    let mut walk = Walk {
        input,
        policy,
        book,
        inventory: input.inventory,
        fill: None,
        unfilled_breach: None,
        unavailable: Vec::new(),
        evicted: None,
    };
    walk.register()?;
    let pending: Vec<(Ts, PendingMinute)> = walk
        .book
        .pending
        .iter()
        .map(|(open, minute)| (*open, *minute))
        .collect();
    let mut judging = true;
    for (open, minute) in pending {
        if judging {
            judging = walk.visit(open, minute)?;
            if walk.fill.is_some() || walk.unfilled_breach.is_some() {
                break;
            }
        } else if minute.provisional.is_none() {
            walk.report_unavailable(open)?;
        }
    }
    Ok(ProtectionEval {
        book: walk.book,
        fill: walk.fill,
        unfilled_breach: walk.unfilled_breach,
        unavailable: walk.unavailable,
        evicted: walk.evicted,
    })
}
