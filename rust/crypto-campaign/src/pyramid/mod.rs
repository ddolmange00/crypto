//! PYRAMID prices, trigger validity and layer plan; BUILD and PYRAMID kept apart (PLAN I30 C70-04;
//! STRATEGY §6 MGMT-03 · MGMT-02 "ACCEPT 뒤 리테스트 봉" row; §5 PB01 불타기 부품 · PB02 추가; §8
//! RISK-00 4 · RISK-04; §9 EXEC-00 2 PYRAMID rows; §12 PARAM-00 `exec.time_box` · `mgmt.add_risk_r`
//! · `mgmt.max_adds`; T12 T13 T15 T36). Pure, no IO.
//!
//! Split of ownership (no duplicated gate):
//! - `reservation::pyramid_limit` owns the MGMT-03 eligibility line, the layer cap
//!   `add_risk_r × R_filled × decay^(n−1)`, the campaign-line check, the cost budget and the
//!   reservation itself (`CampaignBudget::reserve_pyramid`).
//! - This module owns what feeds it: the trigger's validity (② needs the pullback swing confirmed,
//!   T13), the order price and time box of ① / ② (EXEC-00 2), the room gate on the new T at that
//!   price (p* from `crypto_scenario::risk_geometry`), the layer quantity under both MGMT-03 lines
//!   ([`sizing`]) and the PYRAMID ① retest verdict (`PYRAMID_RETEST_FAIL`).
//!
//! BUILD vs PYRAMID: BUILD stages are card stages (`reservation::reserve_stage`, SC-CORE stage table);
//! a PYRAMID is asked only by [`PyramidTrigger`] — a T ACCEPT retest (①) or a PULLBACK_RESUME (②).
//! There is no price-move, R-multiple, average-improvement or loss-recovery trigger (T12; MGMT-03
//! "올랐다는 이유만으로 추가·본전 이동 없음"). While any BUILD reservation is open the reservation
//! gate refuses the add (`BuildOutstanding`).
//!
//! API for the decision list (R11 ACCEPT row → ①, R15 → ②):
//! 1. [`evaluate_pyramid_event`] → [`PyramidPlan`]. `Blocked` lists the reservation gate's
//!    [`PyramidBlock`]s (e.g. `EventWindow`: the event is not consumed — re-evaluate at the first sTF
//!    close after the window, the time box then counts from that close, STATE-05 / T85).
//! 2. `Planned(order)` → `CampaignBudget::reserve_pyramid(request, &order.facts,
//!    order.into_leg(reservation_id, layer_id))`, then the approval path.
//! 3. After a ① fill, each retest sTF close → [`evaluate_retest_layer`]; `Fail` → EXIT that layer
//!    only, reason `PYRAMID_RETEST_FAIL`.
//!
//! Decisions (canon silent):
//! - Price = post-only limit `min(best_bid, anchor + k·A_pin, p*)` (long; short mirrored with
//!   `max(best_ask, anchor − k·A_pin, p*_short)`), aligned to the passive side (long floor, short
//!   ceil). ② "상한 +0.15·A_pin" is the re-peg ceiling `cap_px = min(LH + 0.15·A_pin, p*)`; for ①
//!   the ceiling is the limit itself. BOOK MISSING (`best_quote = None`) → the fixed limit without
//!   the quote term (SC-CORE BOOK row).
//! - p* is `risk_geometry::entry_price_limit` on the new T with `E_rt` as the emergency line (MGMT-03
//!   "새 T 기준 net_room_r ≥ room_min_r"); the room gate is read at the actual limit and fills
//!   `PyramidFacts::room_passes`.
//! - An add priced at or beyond `E_rt` on the loss side cannot be sized (`NotBeyondRealtimeStop`).
//! - Time box: `expires_at = decided_at + bars × sTF`, ① 3 bars, ② 1 bar.
//! - ② validity: both the pullback swing (new HL, long) and the correction's internal LH must be
//!   confirmed at `decided_at` (`available_at ≤ decided_at`), and the sTF close must be strictly
//!   beyond the LH. Otherwise the plan waits and protection stays as it is (T13).
//! - Retest fail (long): `close ≤ mid` with `mid = (lo + hi) / 2` compared exactly as
//!   `2·close ≤ lo + hi`; short `2·close ≥ lo + hi`.
pub mod package;
pub mod sizing;

use std::collections::BTreeSet;

use crypto_domain::ids::{LayerId, ReservationId};
use crypto_domain::instrument::InstrumentSpec;
use crypto_domain::num::{Money, NumError, Px, Qty, Rate, Ts, ceil_to_tick, floor_to_tick};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_scenario::recipe::package::PyramidEvent;
use crypto_scenario::risk_geometry::{
    CostTerms, GateReading, GateThresholds, RoomVerdict, compute_a_buffer, entry_price_limit,
    room_gate,
};

use crate::feasibility::PositionLeg;
use crate::reservation::{CampaignBudget, LegReservation, PyramidBlock, PyramidFacts, PyramidLeg};
use crate::sizing::SizingError;

pub use sizing::{LayerSize, LayerSizingInput, compute_campaign_emergency_loss, size_layer};

/// `Rate` of `units` hundredths.
const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// PYRAMID price and time-box parameters (STRATEGY §12 PARAM-00; all `# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PyramidPolicy {
    /// ① offset `T.hi + 0.10·A_pin` (MGMT-03 가격 ① · EXEC-00 2 PYRAMID ①).
    pub retest_offset_k: Rate,
    /// ② offset `LH + 0.10·A_pin` (MGMT-03 가격 ② · PB01 불타기 부품).
    pub resume_offset_k: Rate,
    /// ② re-peg ceiling `LH + 0.15·A_pin` (MGMT-03 "상한 +0.15·A_pin").
    pub resume_cap_k: Rate,
    /// `exec.time_box` PYRAMID① 3 sTF bars.
    pub retest_time_box_bars: u32,
    /// `exec.time_box` PYRAMID② 1 sTF bar.
    pub resume_time_box_bars: u32,
}

impl PyramidPolicy {
    pub const INITIAL: PyramidPolicy = PyramidPolicy {
        retest_offset_k: hundredths(10),
        resume_offset_k: hundredths(10),
        resume_cap_k: hundredths(15),
        retest_time_box_bars: 3,
        resume_time_box_bars: 1,
    };

    /// Offsets non-negative with the ② offset inside its cap; time boxes at least one bar.
    pub fn validate(&self) -> Result<(), PyramidError> {
        let offsets_ok = self.retest_offset_k.0 >= 0
            && self.resume_offset_k.0 >= 0
            && self.resume_offset_k <= self.resume_cap_k;
        if !offsets_ok || self.retest_time_box_bars == 0 || self.resume_time_box_bars == 0 {
            return Err(PyramidError::InvalidInput("pyramid policy ranges"));
        }
        Ok(())
    }
}

/// A swing with the time it became confirmed (k_trail bars after the extreme).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConfirmedSwing {
    pub px: Px,
    pub available_at: Ts,
}

/// The two PYRAMID request events (MGMT-03; the recipe declares which one it uses).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PyramidTrigger {
    /// ① T ACCEPT (2 bars) confirmed: resting bid in the flipped zone band.
    RetestAfterAccept { flipped_zone: ZoneBand },
    /// ② PULLBACK_RESUME: the sTF `close` through the correction's internal swing (long: LH).
    /// `pullback_swing` is the new HL (long) / LH (short); `None` = not formed yet.
    PullbackResume {
        pullback_swing: Option<ConfirmedSwing>,
        internal_swing: Option<ConfirmedSwing>,
        close: Px,
    },
}

impl PyramidTrigger {
    pub fn event(&self) -> PyramidEvent {
        match self {
            PyramidTrigger::RetestAfterAccept { .. } => PyramidEvent::RetestAfterTAccept,
            PyramidTrigger::PullbackResume { .. } => PyramidEvent::PullbackResume,
        }
    }
}

/// Market and campaign values the plan reads at the decision.
#[derive(Debug, Clone, Copy)]
pub struct PyramidMarket<'a> {
    pub side: Side,
    /// `A_pin` (statistic).
    pub a_pin: f64,
    pub tick: Px,
    /// Best bid (long) / best ask (short); `None` = BOOK MISSING.
    pub best_quote: Option<Px>,
    /// Current `E_rt` (the emergency line of the add, MGMT-03 레이어 line).
    pub e_rt: Px,
    /// Near edge of the management target T after REPLAN (p* and the room gate).
    pub t_near: Px,
    pub terms: CostTerms,
    /// `room_min_r[align]` and `card.cost_multiple`.
    pub thresholds: GateThresholds,
    /// Card sTF (1H or 4H).
    pub stf: Tf,
    /// The sTF close of this evaluation.
    pub decided_at: Ts,
    /// Filled legs of the campaign (campaign line base).
    pub legs: &'a [PositionLeg],
    pub spec: &'a InstrumentSpec,
}

/// Why a ② request waits (no order, protection unchanged).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum PyramidWait {
    /// The pullback low (long) is not confirmed yet (T13).
    PullbackSwingUnconfirmed,
    InternalSwingUnconfirmed,
    /// The sTF close is not beyond the internal swing: no PULLBACK_RESUME.
    NoResumeClose,
}

/// Why an eligible, priced add has no leg.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PyramidSkip {
    NotBeyondRealtimeStop {
        post_px: Px,
        e_rt: Px,
    },
    /// The quantity under the layer / campaign lines does not reach the venue minimum (no round-up).
    BelowVenueMinimum {
        layer_qty: Qty,
        campaign_qty: Qty,
    },
    OverLimit {
        layer_risk: Money,
        campaign_loss_after: Money,
    },
}

/// Order price of an add (EXEC-00 2).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PyramidPrice {
    pub post_px: Px,
    /// Re-peg ceiling (long) / floor (short).
    pub cap_px: Px,
    pub p_star: Px,
}

/// A planned PYRAMID layer, ready for `CampaignBudget::reserve_pyramid`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PyramidOrder {
    pub event: PyramidEvent,
    /// `n` of `Pyramid(n)`.
    pub layer: u8,
    pub price: PyramidPrice,
    pub expires_at: Ts,
    pub size: LayerSize,
    pub layer_cap: Money,
    pub gate: GateReading,
    /// Facts with `room_passes` read at `price.post_px`.
    pub facts: PyramidFacts,
}

impl PyramidOrder {
    /// The reservation leg (`u` against `E_rt`, funding separate — `reserve_pyramid` input).
    pub fn into_leg(&self, reservation_id: ReservationId, layer_id: LayerId) -> PyramidLeg {
        PyramidLeg {
            leg: LegReservation {
                reservation_id,
                layer_id,
                qty: self.size.qty,
                u_px: self.size.u_px,
                leg_cost: self.size.leg_cost,
            },
            funding: self.size.funding,
            campaign_loss_after: self.size.campaign_loss_after,
        }
    }
}

/// Result of [`evaluate_pyramid_event`].
#[derive(Debug, Clone, PartialEq)]
pub enum PyramidPlan {
    Wait(PyramidWait),
    Blocked(BTreeSet<PyramidBlock>),
    Skipped(PyramidSkip),
    Planned(Box<PyramidOrder>),
}

/// Malformed input or arithmetic failure.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum PyramidError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Sizing(#[from] SizingError),
    #[error("integer overflow in the PYRAMID plan")]
    Overflow,
    #[error("{0:?} is not a scenario timeframe (1H / 4H)")]
    NotScenarioTf(Tf),
    #[error("invalid PYRAMID input: {0}")]
    InvalidInput(&'static str),
}

fn is_confirmed(swing: Option<ConfirmedSwing>, at: Ts) -> Option<ConfirmedSwing> {
    swing.filter(|swing| swing.available_at <= at)
}

/// ② validity (module decision); ① is valid once T ACCEPT is confirmed.
pub fn evaluate_trigger(
    side: Side,
    trigger: &PyramidTrigger,
    decided_at: Ts,
) -> Result<Px, PyramidWait> {
    match *trigger {
        PyramidTrigger::RetestAfterAccept { flipped_zone } => Ok(match side {
            Side::Long => flipped_zone.hi,
            Side::Short => flipped_zone.lo,
        }),
        PyramidTrigger::PullbackResume {
            pullback_swing,
            internal_swing,
            close,
        } => {
            is_confirmed(pullback_swing, decided_at)
                .ok_or(PyramidWait::PullbackSwingUnconfirmed)?;
            let internal = is_confirmed(internal_swing, decided_at)
                .ok_or(PyramidWait::InternalSwingUnconfirmed)?;
            let resumed = match side {
                Side::Long => close > internal.px,
                Side::Short => close < internal.px,
            };
            if resumed {
                Ok(internal.px)
            } else {
                Err(PyramidWait::NoResumeClose)
            }
        }
    }
}

fn offset_from(side: Side, anchor: Px, k: Rate, a_pin: f64) -> Result<Px, PyramidError> {
    let buffer = compute_a_buffer(k, a_pin)?;
    Ok(match side {
        Side::Long => anchor.checked_add(buffer)?,
        Side::Short => anchor.checked_sub(buffer)?,
    })
}

/// Order price of ① / ② at `anchor` (the flipped zone edge or the internal swing).
pub fn compute_pyramid_price(
    event: PyramidEvent,
    anchor: Px,
    market: &PyramidMarket<'_>,
    policy: &PyramidPolicy,
) -> Result<PyramidPrice, PyramidError> {
    let side = market.side;
    let (offset_k, cap_k) = match event {
        PyramidEvent::RetestAfterTAccept => (policy.retest_offset_k, policy.retest_offset_k),
        PyramidEvent::PullbackResume => (policy.resume_offset_k, policy.resume_cap_k),
    };
    let base = offset_from(side, anchor, offset_k, market.a_pin)?;
    let cap = offset_from(side, anchor, cap_k, market.a_pin)?;
    let p_star = entry_price_limit(
        side,
        market.t_near,
        market.e_rt,
        &market.terms,
        market.thresholds,
        market.tick,
    )?;
    let (post, cap) = match side {
        Side::Long => {
            let quoted = market.best_quote.map_or(base, |bid| bid.min(base));
            (quoted.min(p_star), cap.min(p_star))
        }
        Side::Short => {
            let quoted = market.best_quote.map_or(base, |ask| ask.max(base));
            (quoted.max(p_star), cap.max(p_star))
        }
    };
    let align = |px: Px| match side {
        Side::Long => floor_to_tick(px, market.tick),
        Side::Short => ceil_to_tick(px, market.tick),
    };
    Ok(PyramidPrice {
        post_px: align(post)?,
        cap_px: align(cap)?,
        p_star,
    })
}

fn compute_expiry(market: &PyramidMarket<'_>, bars: u32) -> Result<Ts, PyramidError> {
    let interval = match market.stf {
        Tf::M15 | Tf::H1 | Tf::H4 => market.stf.fixed_interval(),
        _ => None,
    }
    .ok_or(PyramidError::NotScenarioTf(market.stf))?;
    Ok(market
        .decided_at
        .checked_add(interval.checked_mul(i64::from(bars))?)?)
}

/// Plans one PYRAMID layer (module doc, API step 1).
pub fn evaluate_pyramid_event(
    budget: &CampaignBudget,
    facts: &PyramidFacts,
    trigger: &PyramidTrigger,
    market: &PyramidMarket<'_>,
    policy: &PyramidPolicy,
) -> Result<PyramidPlan, PyramidError> {
    policy.validate()?;
    let anchor = match evaluate_trigger(market.side, trigger, market.decided_at) {
        Ok(anchor) => anchor,
        Err(wait) => return Ok(PyramidPlan::Wait(wait)),
    };
    let event = trigger.event();
    let price = compute_pyramid_price(event, anchor, market, policy)?;
    let gate = room_gate(
        market.side,
        price.post_px,
        market.e_rt,
        market.t_near,
        &market.terms,
        market.thresholds,
    )?;
    let facts = PyramidFacts {
        room_passes: gate.verdict == RoomVerdict::Pass,
        ..*facts
    };
    let blocks = budget.evaluate_pyramid_eligibility(&facts);
    if !blocks.is_empty() {
        return Ok(PyramidPlan::Blocked(blocks));
    }
    let beyond = match market.side {
        Side::Long => price.post_px > market.e_rt,
        Side::Short => price.post_px < market.e_rt,
    };
    if !beyond {
        return Ok(PyramidPlan::Skipped(PyramidSkip::NotBeyondRealtimeStop {
            post_px: price.post_px,
            e_rt: market.e_rt,
        }));
    }
    let layer = budget.adds_filled().saturating_add(1);
    let layer_cap = budget.pyramid_layer_cap(layer)?;
    let size = match size_layer(&LayerSizingInput {
        side: market.side,
        post_px: price.post_px,
        e_rt: market.e_rt,
        terms: market.terms,
        layer_cap,
        r0_plan: budget.r0_plan(),
        legs: market.legs,
        spec: market.spec,
    })? {
        Ok(size) => size,
        Err(skip) => return Ok(PyramidPlan::Skipped(skip)),
    };
    let bars = match event {
        PyramidEvent::RetestAfterTAccept => policy.retest_time_box_bars,
        PyramidEvent::PullbackResume => policy.resume_time_box_bars,
    };
    Ok(PyramidPlan::Planned(Box::new(PyramidOrder {
        event,
        layer,
        price,
        expires_at: compute_expiry(market, bars)?,
        size,
        layer_cap,
        gate,
        facts,
    })))
}

/// PYRAMID ① layer at a retest sTF close (MGMT-02 "ACCEPT 뒤 리테스트 봉").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum RetestLayerVerdict {
    /// Close at or through the flipped zone's mid: EXIT this layer only (`PYRAMID_RETEST_FAIL`).
    Fail,
    /// RETEST_HOLD close: the layer is confirmed.
    Confirmed,
    /// Neither yet: keep it.
    Pending,
}

/// Retest verdict of a filled ① layer (module decision on the mid compare).
pub fn evaluate_retest_layer(
    side: Side,
    flipped_zone: ZoneBand,
    close: Px,
    retest_hold: bool,
) -> RetestLayerVerdict {
    let doubled = 2 * i128::from(close.0);
    let span = i128::from(flipped_zone.lo.0) + i128::from(flipped_zone.hi.0);
    let failed = match side {
        Side::Long => doubled <= span,
        Side::Short => doubled >= span,
    };
    if failed {
        RetestLayerVerdict::Fail
    } else if retest_hold {
        RetestLayerVerdict::Confirmed
    } else {
        RetestLayerVerdict::Pending
    }
}
