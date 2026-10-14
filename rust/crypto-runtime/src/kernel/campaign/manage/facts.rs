//! Management facts whose producers live outside the campaign state (`super` module docs): the
//! R10 gates, the R3 margin re-check at mark, the R7 higher-TF opposite structure, the
//! THESIS_DEGRADE facts and the PULLBACK_RESUME continuation proof (STRATEGY §6 MGMT-00 · MGMT-01;
//! §8 RISK-00 3 · `risk.liq_buffer`; §5 SC-CORE 「청산 실행 가능성」; PLAN I33 C90-02).
//!
//! Decisions (canon silent):
//! - **DATA_GAP** = a D1 / 4H / 1H bar capability of the symbol not READY at the barrier
//!   (`crypto_scenario::tags::evaluate_readiness` bar rows).
//!   **MARK_UNAVAILABLE** = no mark minute closed at the barrier (`SymbolLane::marks`; in replay
//!   the S4 minute is the Tape bar, so a missing bar is a missing mark). **LLM 폴백** is no R10
//!   gate (STRATEGY D-41: a FALLBACK classification is an alert only, `TextContext::read_fallback_alerts`).
//! - **Margin re-check at mark**: the isolated liquidation price of the campaign's inventory at
//!   its average, at the highest `L*` granted to its legs (`ManagementMemory::leverage`), against
//!   the current `E_rt` and buffer `B = slip + ceil(k·A_pin)` (`feasibility::compute_liq_buffer`):
//!   violated when liquidation lies on the loss side of `E_rt ∓ B` — the canon's
//!   `|P̄ − liq| ≥ |P̄ − E_rt| + B` read on the loss side only, so a ratcheted `E_rt` on the profit
//!   side never reports a violation. With the single-tier MMR table no reduce moves the isolated
//!   liquidation price, so `feasible_reduce_qty` is `None` (R3 → EXIT).
//! - **Higher-TF opposite structure** (R7): `crypto_map::trend::assess_trend` on the 4H bars for a
//!   1H card (D1 for a 4H card) at the card-sTF close, its `structure.flip` against the campaign
//!   side, `opposite`, with `available_at` after the first fill and not read before; the zone is
//!   intact by construction (a dead thesis is R5 earlier in the list).
//! - **Degrade facts** at the card-sTF close: `flow_weakened` = an RF3 · RF4 · RF6 item in the
//!   card's `conflicting_evidence` on its current revision (none once the card left the book);
//!   `alignment_downgraded` = `crypto_map::alignment::evaluate_alignment` on the map frame of this
//!   close below the entry alignment; `room_recheck_failed` = the room gate at the mark against
//!   the management T and the current `E_rt` fails while T is not reached yet (a reached T is
//!   the ACCEPT / REJECT rows' business).
//! - **PULLBACK_RESUME** (long; short mirrored): the latest confirmed `k_trail` swing low above
//!   the average (the new HL), the last confirmed swing high before it that is below the swing
//!   high preceding it (the correction's internal LH), and this sTF close the first close above
//!   that LH (`crypto_campaign::pyramid::evaluate_trigger`).
use crypto_campaign::feasibility::{
    IsolatedPosition, MaintenanceTerms, PositionLeg, compute_liq_buffer, compute_liquidation_price,
};
use crypto_campaign::manage::{DegradeFacts, GateFacts, MarginFacts};
use crypto_campaign::pyramid::{ConfirmedSwing, PyramidTrigger, evaluate_trigger};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::{EvidenceSource, FirstTargetRef, ZoneBand};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Maturity};
use crypto_map::alignment::evaluate_alignment;
use crypto_map::producers::pivots::{ConfirmedPivot, compute_confirmed_pivots};
use crypto_map::trend::{TrendSide, assess_trend};
use crypto_scenario::risk_geometry::{RoomVerdict, room_gate};

use super::manage_error;
use crate::dump::lsm::{TrendRequest, compute_trend};
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::{CampaignState, DecisionState};
use crate::kernel::symbol::SymbolLane;

/// Alignment and maturity read from the map frame at a card-sTF close.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct TrendFrame {
    pub alignment: Alignment,
    pub maturity: Maturity,
}

/// The management runner alignment (entry alignment, WITH after PROMOTE).
pub(crate) fn management_alignment(c: &CampaignState) -> Alignment {
    c.mgmt.alignment.unwrap_or(c.alignment)
}

/// The management target band T and its ε: the pinned T1 view; after an accepted T with no
/// blocking view beyond, the MGMT-04 BLUE_SKY virtual target as a degenerate band (L-3); without
/// either (T1 is no view — the SB/RF approach-origin band of OBS-04, or a view the entry could not
/// read) the card's own T1: the approach-origin band, else the degenerate band at `T1_near`, with
/// the episode ε. Never the entry anchor: a rejection card's anchor lies on the stop side, so a T
/// priced off it put a short's TACTICAL take-profit above the entry and booked a loss as
/// `TACTICAL_TP` (ETH H4 RF 2025-06-10 04:15, `pipeline/results/session_20261012_map_hierarchy.md`).
pub(crate) fn read_target_band(c: &CampaignState) -> (ZoneBand, Px) {
    if let Some(target) = c.target {
        return (target.zone, target.eps);
    }
    if let Some(sky) = c.mgmt.blue_sky {
        let band = ZoneBand {
            lo: sky.px,
            hi: sky.px,
        };
        return (band, c.geometry.eps);
    }
    let targets = &c.card.targets;
    let band = match targets.t1 {
        FirstTargetRef::ApproachOrigin { band } => band,
        FirstTargetRef::View { .. } => ZoneBand {
            lo: targets.t1_near,
            hi: targets.t1_near,
        },
    };
    (band, c.geometry.eps)
}

/// Near edge of the management target T (long `T.lo`, short `T.hi`).
pub(crate) fn target_near(c: &CampaignState) -> Px {
    let (zone, _) = read_target_band(c);
    match c.side {
        Side::Long => zone.lo,
        Side::Short => zone.hi,
    }
}

/// The higher TF whose opposite structure R7 reads (1H card = 4H, 4H card = D1, MGMT-01; 15m card
/// = 1H, D-50 — the next scenario TF up, as for 1H).
fn higher_tf(stf: Tf) -> Option<Tf> {
    match stf {
        Tf::M15 => Some(Tf::H1),
        Tf::H1 => Some(Tf::H4),
        Tf::H4 => Some(Tf::D1),
        _ => None,
    }
}

impl StepCampaign<'_> {
    /// R10 gates of `lane`'s symbol at this barrier (module docs): the declared bar tier and the
    /// Tape's capability facts (`DecisionState::capabilities`, symbol or global) for DATA_GAP, the
    /// `STORAGE` fact for W4.
    pub(super) fn build_gate_facts(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
    ) -> Result<GateFacts, KernelError> {
        let symbol = lane.symbol();
        let (_, caps) = lane.step_costs(self.at)?;
        let fact = |scope: Option<Symbol>, capability: Capability| {
            state
                .capabilities
                .get(&(scope, capability))
                .is_some_and(|fact| *fact != CapabilityState::Ready)
        };
        let data_gap = [Tf::D1, Tf::H4, Tf::H1]
            .iter()
            .any(|tf| !caps.is_bar_ready(*tf))
            || fact(Some(symbol), Capability::Ohlcv1m)
            || fact(None, Capability::Ohlcv1m);
        let minute_open = Ts(self.at.0 - crypto_domain::num::Dur::MINUTE.0);
        Ok(GateFacts {
            package_unavailable: false,
            package_awaiting: false,
            package_add_blocked: false,
            data_gap,
            mark_unavailable: !lane.marks.contains_key(&minute_open),
            event_window: self.is_in_event_window(),
            storage_w4: fact(None, Capability::Storage),
        })
    }

    /// R3 margin re-check at mark (module docs).
    pub(super) fn build_margin_facts(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        avg: Px,
    ) -> Result<MarginFacts, KernelError> {
        let none = MarginFacts {
            buffer_violated: false,
            feasible_reduce_qty: None,
        };
        let (Some(protection), Some(spec)) = (c.protection, self.config.specs.get(&c.symbol))
        else {
            return Ok(none);
        };
        if c.inventory().0 <= 0 || c.mgmt.leverage == 0 {
            return Ok(none);
        }
        let position = IsolatedPosition::from_legs(
            c.side,
            &[PositionLeg {
                px: avg,
                qty: c.inventory(),
            }],
        )
        .map_err(manage_error)?;
        let terms = MaintenanceTerms::from(spec);
        let liquidation =
            compute_liquidation_price(&position, c.mgmt.leverage, &terms).map_err(manage_error)?;
        let slip = crate::kernel::protection::compute_exit_slip(lane, self.config, self.at)?;
        let buffer = compute_liq_buffer(&self.config.policies.risk, slip, c.geometry.a_f64)
            .map_err(manage_error)?;
        let e_rt = protection.realtime_stop.px;
        let violated = match c.side {
            Side::Long => liquidation.0 > e_rt.0.saturating_sub(buffer.0),
            Side::Short => liquidation.0 < e_rt.0.saturating_add(buffer.0),
        };
        Ok(MarginFacts {
            buffer_violated: violated,
            feasible_reduce_qty: None,
        })
    }

    /// R7: the higher-TF opposite structure confirmed at this card-sTF close (module docs);
    /// `Some(available_at)` of the flip when it fires.
    pub(super) fn read_htf_opposite(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        stf_close: bool,
    ) -> Result<Option<Ts>, KernelError> {
        let (true, Some(tf), Some(opened)) = (stf_close, higher_tf(c.stf), c.opened_at) else {
            return Ok(None);
        };
        let policies = &self.config.policies;
        let bars = lane
            .bar_book()
            .read_closed(tf, lane.history_start(), self.at)
            .unwrap_or(&[]);
        let bars = &bars[bars.len().saturating_sub(self.config.trend_bars)..];
        let trend = assess_trend(tf, bars, self.at, &policies.map, &policies.trend)
            .map_err(manage_error)?;
        let opposite = match c.side {
            Side::Long => TrendSide::Down,
            Side::Short => TrendSide::Up,
        };
        Ok(trend
            .structure
            .flip
            .filter(|flip| flip.opposite && flip.side == opposite)
            .filter(|flip| flip.available_at > opened && flip.available_at <= self.at)
            .filter(|flip| {
                c.mgmt
                    .htf_flip_seen
                    .is_none_or(|seen| flip.available_at > seen)
            })
            .map(|flip| flip.available_at))
    }

    /// The map frame's alignment for the campaign side and the card-sTF maturity at this close
    /// (`None` = no view set or no trend reading).
    pub(crate) fn read_trend_frame(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        mark: Px,
    ) -> Option<TrendFrame> {
        let report = self.compute_card_trend(lane, c, mark)?;
        // A frame needs this close's D1 and 4H readings.
        let has = |tf: Tf| report.line.readings.iter().any(|reading| reading.tf == tf);
        if !(has(Tf::D1) && has(Tf::H4)) {
            return None;
        }
        // The reading's own frame (D-1 ① lean included), never a second derivation of it.
        let frame = crypto_map::alignment::MapFrame {
            map_bias: report.line.map_bias,
            map_bias_source: report.line.map_bias_source,
            flow: report.line.flow,
        };
        Some(TrendFrame {
            alignment: evaluate_alignment(c.side, &frame),
            maturity: report
                .context
                .map_or(Maturity::Unknown, |context| context.maturity),
        })
    }

    /// The card-sTF trend reading of this close against the view set in force (`None` = no view
    /// set or no reading).
    fn compute_card_trend(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        mark: Px,
    ) -> Option<crate::dump::lsm::TrendReport> {
        let lanes = lane.lanes();
        let lane_view = lanes.iter().find(|l| l.stf == c.stf)?;
        let views = lane_view.views?;
        let policies = &self.config.policies;
        let request = TrendRequest {
            book: lane.bar_book(),
            history_start: lane.history_start(),
            map: &policies.map,
            trend: &policies.trend,
            stf: c.stf,
            close: self.at,
            trend_bars: Some(self.config.trend_bars),
        };
        compute_trend(&request, Some((views, mark)), lane_view.lsm).ok()
    }

    /// MGMT-04 BLUE_SKY beyond `beyond` (an accepted T with no blocking view past it): the card
    /// rule's virtual target, `beyond` far edge +/- the last confirmed card-sTF leg height
    /// (`crypto_map::targets::compute_blue_sky`), as a zero-width band. `None` = no confirmed leg
    /// or no reading at this close: nothing is synthesized (2026-10-14 pre-shadow review L-3).
    pub(crate) fn read_blue_sky_target(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        beyond: ZoneBand,
        mark: Px,
    ) -> Option<ZoneBand> {
        let report = self.compute_card_trend(lane, c, mark)?;
        let leg = crypto_map::targets::read_confirmed_leg(&report.card);
        let px = crypto_map::targets::compute_blue_sky(beyond, c.side, leg, self.at).ok()?;
        Some(ZoneBand { lo: px, hi: px })
    }

    /// THESIS_DEGRADE facts at a card-sTF close (module docs); default between closes.
    pub(super) fn build_degrade_facts(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        stf_close: bool,
        mark: Option<Px>,
    ) -> Result<DegradeFacts, KernelError> {
        let (true, Some(mark), Some(protection)) = (stf_close, mark, c.protection) else {
            return Ok(DegradeFacts::default());
        };
        let card = lane.book().read_card(c.card_id).map_err(manage_error)?;
        let flow_weakened = card.as_ref().is_some_and(|book| {
            book.card.conflicting_evidence.iter().any(|item| {
                matches!(
                    item.source,
                    EvidenceSource::Rf3 | EvidenceSource::Rf4 | EvidenceSource::Rf6
                )
            })
        });
        let alignment_downgraded = self
            .read_trend_frame(lane, c, mark)
            .is_some_and(|frame| frame.alignment < c.alignment);
        let room_recheck_failed = match card {
            Some(book) if !c.mgmt.target_reached => match self.compute_terms(lane, book.card)? {
                Some(terms) => {
                    let thresholds = self
                        .config
                        .policies
                        .scenario
                        .gate_thresholds(management_alignment(c));
                    let reading = room_gate(
                        c.side,
                        mark,
                        protection.realtime_stop.px,
                        target_near(c),
                        &terms,
                        thresholds,
                    )
                    .map_err(manage_error)?;
                    reading.verdict != RoomVerdict::Pass
                }
                None => false,
            },
            _ => false,
        };
        Ok(DegradeFacts {
            flow_weakened,
            alignment_downgraded,
            room_recheck_failed,
        })
    }

    /// PULLBACK_RESUME confirmed at this card-sTF close (module docs).
    pub(super) fn read_pullback_resume(
        &self,
        c: &CampaignState,
        trigger: Option<&PyramidTrigger>,
    ) -> bool {
        trigger.is_some_and(|trigger| evaluate_trigger(c.side, trigger, self.at).is_ok())
    }

    /// The ② trigger of this card-sTF close (module docs): the confirmed pullback and internal
    /// swings with the close, when this close is the first one beyond the internal swing.
    pub(crate) fn read_pullback_trigger(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        avg: Px,
    ) -> Option<PyramidTrigger> {
        let opened = c.opened_at?;
        let bars = lane.bar_book().read_closed(c.stf, Ts(opened.0), self.at)?;
        let open = c.stf.bar_open(Ts(self.at.0 - 1)).ok()?;
        let bar = bars.last().filter(|bar| bar.open_time == open)?;
        let k = self.config.policies.entry.k_trail as usize;
        let pivots = compute_confirmed_pivots(bars, k);
        let (pullback, internal) = find_pullback_swings(c.side, &pivots, avg)?;
        let confirmed = |pivot: &ConfirmedPivot| -> Option<ConfirmedSwing> {
            Some(ConfirmedSwing {
                px: pivot.price,
                available_at: bars
                    .get(pivot.index + k)
                    .and_then(|bar| bar.close_time().ok())?,
            })
        };
        let previous = bars.get(bars.len().checked_sub(2)?)?;
        if previous.close_time().ok()? != bar.open_time {
            return None;
        }
        let first_beyond = match c.side {
            Side::Long => previous.close <= internal.price,
            Side::Short => previous.close >= internal.price,
        };
        if !first_beyond {
            return None;
        }
        Some(PyramidTrigger::PullbackResume {
            pullback_swing: Some(confirmed(pullback)?),
            internal_swing: Some(confirmed(internal)?),
            close: bar.close,
        })
    }
}

/// `(pullback swing, internal swing)` of the latest correction (module docs; long: the new HL
/// above the average and the LH before it that is below the high preceding it).
fn find_pullback_swings(
    side: Side,
    pivots: &[ConfirmedPivot],
    avg: Px,
) -> Option<(&ConfirmedPivot, &ConfirmedPivot)> {
    let want_high = side == Side::Short;
    let favourable = |px: Px| match side {
        Side::Long => px > avg,
        Side::Short => px < avg,
    };
    let (index, pullback) = pivots
        .iter()
        .enumerate()
        .rev()
        .find(|(_, p)| p.high == want_high && favourable(p.price))?;
    let earlier = &pivots[..index];
    let (inner_index, internal) = earlier
        .iter()
        .enumerate()
        .rev()
        .find(|(_, p)| p.high != want_high)?;
    let preceding = earlier[..inner_index]
        .iter()
        .rev()
        .find(|p| p.high != want_high)?;
    let lower = match side {
        Side::Long => internal.price < preceding.price,
        Side::Short => internal.price > preceding.price,
    };
    lower.then_some((pullback, internal))
}
