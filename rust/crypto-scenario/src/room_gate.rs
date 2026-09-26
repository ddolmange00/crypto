//! Card room gate (STRATEGY §5 SC-CORE 생성 조건 ③ · ④ · 수명표 REVISED row; §9 EXEC-00 1;
//! PLAN I26 C50-02, T29a · T40c · T63 · T64 · T66 · T98). Pure; the formulas are
//! `risk_geometry`'s.
//!
//! The gate price is the first planned stage's worst allowed price ("기준가 = 첫 계획 단계의 허용
//! 최악가"). Every first stage (SCOUT, or CONFIRMATION for a card without SCOUT) pegs at
//! `min(best_bid, edge + exec.peg_cap·A_s, p*)` (long; short mirrored), so the worst price the peg
//! can reach is the cap `hi + 0.15·A_s` (long) / `lo − 0.15·A_s` (short).
//!
//! Decisions (canon silent or conflicting):
//! - **The gate is evaluated at the cap, not at `min(cap, p*)`.** At `min(cap, p*)` the gate would
//!   pass by construction whenever `p* < cap`, and FX-0918-A (design §I-1a, every row gated at
//!   `edge ± 0.15·A`, e.g. "Ztop RB P = 77,838.1" failing at net 0.205) could never produce its
//!   expected 0 cards. p* bounds the order: [`CardGate::order_limit`] = `min(cap, p*, cost bound)`
//!   (I17), which equals the cap whenever the gate passes at creation.
//! - ④ (`|entry − E| > |entry − I| + tick`) is checked at the gate price before the gate: a
//!   profile that cannot place E beyond I is INCOMPLETE_PROFILE (N11) whatever the room.
//! - `T1_near` is aligned toward the entry (long floor, short ceil; ARCHITECTURE §5-2 "여지 게이트
//!   목표가"); the cap floors (long) / ceils (short) after the ceil-rounded `peg_cap·A_s` buffer.
use crypto_domain::num::stop_outward;
use crypto_domain::num::{NumError, Px, Rate, ceil_to_tick, floor_to_tick};
use crypto_domain::symbol::Side;

use crate::risk_geometry::{
    CostTerms, GateReading, GateThresholds, RoomVerdict, compute_a_buffer, compute_thesis_line,
    emergency_line, entry_price_limit, is_profile_complete, room_gate,
};

/// Zone geometry a card measures with: the sTF view before TOUCH, the frozen episode after.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct AnchorGeometry {
    pub lo: Px,
    pub hi: Px,
    pub eps: Px,
    /// `A_s` (view) or the frozen episode `A`; `A_pin` for E until a fill pins it.
    pub a: f64,
}

/// First-stage worst allowed price: long `hi + peg_cap·A` floored, short `lo − peg_cap·A` ceiled.
pub fn compute_entry_cap(
    side: Side,
    anchor: &AnchorGeometry,
    peg_cap_k: Rate,
    tick: Px,
) -> Result<Px, NumError> {
    let buffer = compute_a_buffer(peg_cap_k, anchor.a)?;
    match side {
        Side::Long => floor_to_tick(anchor.hi.checked_add(buffer)?, tick),
        Side::Short => ceil_to_tick(anchor.lo.checked_sub(buffer)?, tick),
    }
}

/// Inputs of one card gate.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CardGateInput {
    pub side: Side,
    pub anchor: AnchorGeometry,
    /// `T1_near` as the map gives it (not yet tick-aligned).
    pub t1_near: Px,
    /// `sweep_low_since_TOUCH` (long) / `sweep_high_since_TOUCH` (short); `None` before a TOUCH.
    pub sweep: Option<Px>,
    pub terms: CostTerms,
    pub thresholds: GateThresholds,
    pub peg_cap_k: Rate,
    pub emergency_m: Rate,
    pub tick: Px,
}

/// The gate at the reference price.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CardGate {
    /// Gate price = the first stage's worst allowed price (the cap).
    pub reference_px: Px,
    pub thesis_px: Px,
    pub emergency_px: Px,
    /// Tick-aligned `T1_near`.
    pub t1_near: Px,
    pub reading: GateReading,
    /// `min(cap, p*, cost bound)` long / `max(…)` short (I17).
    pub order_limit: Px,
}

/// Gate outcome: the numbers are kept for the funnel (why-not) in every case.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardGateOutcome {
    Pass(CardGate),
    Fail(CardGate),
    /// ④ failed (N11); `gate` holds the lines at the reference price.
    IncompleteProfile(CardGate),
}

impl CardGateOutcome {
    pub fn gate(&self) -> &CardGate {
        match self {
            CardGateOutcome::Pass(gate)
            | CardGateOutcome::Fail(gate)
            | CardGateOutcome::IncompleteProfile(gate) => gate,
        }
    }
}

/// SC-CORE ③ · ④ for one card (module doc).
pub fn evaluate_card_gate(input: &CardGateInput) -> Result<CardGateOutcome, NumError> {
    let (side, tick, anchor) = (input.side, input.tick, &input.anchor);
    let thesis_px = compute_thesis_line(side, anchor.lo, anchor.hi, anchor.eps)?;
    let emergency_px = emergency_line(
        side,
        thesis_px,
        input.sweep,
        anchor.a,
        input.emergency_m,
        tick,
    )?;
    let t1_near = stop_outward(input.t1_near, tick, side)?;
    let reference_px = compute_entry_cap(side, anchor, input.peg_cap_k, tick)?;
    let reading = room_gate(
        side,
        reference_px,
        emergency_px,
        t1_near,
        &input.terms,
        input.thresholds,
    )?;
    let limit = entry_price_limit(
        side,
        t1_near,
        emergency_px,
        &input.terms,
        input.thresholds,
        tick,
    )?;
    let order_limit = match side {
        Side::Long => reference_px.min(limit),
        Side::Short => reference_px.max(limit),
    };
    let gate = CardGate {
        reference_px,
        thesis_px,
        emergency_px,
        t1_near,
        reading,
        order_limit,
    };
    if !is_profile_complete(reference_px, thesis_px, emergency_px, tick) {
        return Ok(CardGateOutcome::IncompleteProfile(gate));
    }
    Ok(match reading.verdict {
        RoomVerdict::Pass => CardGateOutcome::Pass(gate),
        RoomVerdict::RoomFail | RoomVerdict::CostFail => CardGateOutcome::Fail(gate),
    })
}
