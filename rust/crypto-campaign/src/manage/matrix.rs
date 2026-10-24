//! T event × alignment matrix (STRATEGY §6 MGMT-02, long; short = mirror) and its prices
//! (MGMT-04 TACTICAL resting, T1_NEAR_REJECT floor, rule C, ACCEPT floor).
//!
//! Decisions (canon silent):
//! - "—" cells (AGAINST × CLOSE_BREAK · ACCEPT · retest bar · BREAK_FAIL) are
//!   `UNKNOWN_UNSUPPORTED` (MGMT-01: "지원하지 않는 조합은 R10 `UNKNOWN_UNSUPPORTED`"), so is a
//!   TOUCH that reports no fill and a NEAR_REJECT without its sTF bar.
//! - AGAINST × REJECT "(이미 전량)" holds when no runner is left (a still-resting TACTICAL stays);
//!   a runner left under AGAINST (ablation ⑬ `runner_fraction.against` > 0, or a runner rested
//!   before the R7 latch) gets the REJECT runner rule like any runner.
//! - "첫 체결" re-rests TACTICAL on every BUILD fill, not only the first (MGMT-04 "매 T 사건에서
//!   현재 재고에 적용"): the TACTICAL share then follows the current inventory.
//! - AGAINST × TOUCH closes the remainder marketable (`T1_FULL`): "전량 → CLOSED", also when the
//!   R7 latch turned a WITH campaign's column to AGAINST after its TACTICAL was rested at 40 %.
//! - A BREAK_FAIL share `< 1` is labelled `T1_BREAK_FAIL{HALF}`, `= 1` `{ALL}` (the exit-reason
//!   set names only those two).
//! - Prices: A-multiples ceil (ARCHITECTURE §5-2 buffers ceil); the TACTICAL limit and the
//!   near-reject floor are take-profit prices, aligned toward the entry (long floor, short ceil,
//!   §5-2 row 3 = `stop_outward`).
use crypto_domain::campaign::TEvent;
use crypto_domain::num::{E8, NumError, Px, Qty, Rate, Rounding, floor_to_step, stop_outward};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::symbol::Side;
use crypto_domain::trend::Alignment;

use crypto_scenario::cards::policy::AlignmentTable;

use super::input::{ManageInput, StfBar};
use super::policy::MgmtPolicy;
use crate::promotion::compute_accept_stop_floor;
use crate::ratchet::no_retreat::more_protective_stop;

/// One cell of MGMT-02.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum MatrixCell {
    /// 첫 체결 또는 APPROACH: TACTICAL share post-only at `T_near + tp_offset·A_pin`.
    RestTactical,
    /// T1_NEAR_REJECT: TACTICAL unfilled (AGAINST: whole inventory) post-only at the floor.
    NearReject,
    /// TOUCH (resting fill): record the REDUCE; AGAINST closes.
    TacticalFill,
    /// REJECT(HELD): rule C on the runner.
    RejectRunner,
    /// AGAINST × REJECT: already full.
    AlreadyFull,
    /// CLOSE_BREAK: HOLD, resting kept, add 0.
    CloseBreakHold,
    /// ACCEPT(2봉): raise S, cancel resting, REPLAN, PYRAMID ① (NEUTRAL: PROMOTE check).
    Accept,
    /// Retest bar after ACCEPT with a PYRAMID ① layer possible (WITH / promoted).
    RetestBar,
    /// NEUTRAL retest bar before PROMOTE: no layer exists.
    RetestBeforePromote,
    /// BREAK_FAIL: realize the column's runner share (+ WITH trail).
    BreakFail,
    /// LEAVE: HOLD (protection handles it).
    Leave,
    /// "—" or inconsistent facts → R10 `UNKNOWN_UNSUPPORTED`.
    Unsupported,
    /// T TOUCH while the TACTICAL has not filled yet (a normal wait, not a "—" cell): R10
    /// `AWAITING_OBSERVATION` (M-3).
    AwaitingTactical,
}

/// The cell of this evaluation for `column` (the R7 latch column already applied); `None` = no
/// matrix event (NONE without a fill, EXPIRE → R17).
pub fn evaluate_matrix_cell(input: &ManageInput, column: Alignment) -> Option<MatrixCell> {
    use MatrixCell as C;
    let against = column == Alignment::Against;
    let target = &input.target;
    let cell = match target.event {
        TEvent::None if input.position.layer_filled => C::RestTactical,
        TEvent::None | TEvent::Expire => return None,
        TEvent::Approach => C::RestTactical,
        TEvent::NearReject if target.stf_bar.is_none() => C::Unsupported,
        TEvent::NearReject => C::NearReject,
        TEvent::Touch if target.tactical_filled_qty.0 <= 0 => C::AwaitingTactical,
        TEvent::Touch => C::TacticalFill,
        TEvent::Reject if against && !has_runner(input) => C::AlreadyFull,
        TEvent::Reject => C::RejectRunner,
        TEvent::Leave => C::Leave,
        TEvent::CloseBreak | TEvent::Accept | TEvent::RetestHold | TEvent::BreakFail if against => {
            C::Unsupported
        }
        TEvent::CloseBreak => C::CloseBreakHold,
        TEvent::Accept => C::Accept,
        TEvent::RetestHold if column == Alignment::Neutral => C::RetestBeforePromote,
        TEvent::RetestHold => C::RetestBar,
        TEvent::BreakFail => C::BreakFail,
    };
    Some(cell)
}

/// Inventory not covered by the resting TACTICAL is positive.
fn has_runner(input: &ManageInput) -> bool {
    input.position.inventory > input.position.tactical_resting_qty
}

/// `rate × A_pin` in price, ceil (§5-2 buffers ceil); the sign of `rate` is kept.
pub(super) fn compute_a_distance(rate: Rate, a_pin: f64) -> Result<Px, NumError> {
    let magnitude = Px::from_stat(a_pin * Rate(rate.0.abs()).to_f64(), Rounding::Ceil)?;
    Ok(if rate.0 < 0 {
        Px(-magnitude.0)
    } else {
        magnitude
    })
}

/// Price `distance` toward the favourable side (long up, short down).
fn move_favourable(side: Side, px: Px, distance: Px) -> Result<Px, NumError> {
    match side {
        Side::Long => px.checked_add(distance),
        Side::Short => px.checked_sub(distance),
    }
}

/// `T_near`: long `T.lo`, short `T.hi` (SC-CORE `targets.t1_near`).
pub(super) fn target_near(side: Side, zone: ZoneBand) -> Px {
    match side {
        Side::Long => zone.lo,
        Side::Short => zone.hi,
    }
}

/// `width × (T.hi − T.lo)`, ceil (exact i128).
fn compute_width_distance(zone: ZoneBand, width: Rate) -> Result<Px, NumError> {
    let span = i128::from(zone.hi.0) - i128::from(zone.lo.0);
    let scaled = span * i128::from(width.0);
    let e8 = i128::from(E8);
    let distance = scaled / e8 + i128::from(scaled % e8 > 0);
    i64::try_from(distance)
        .map(Px)
        .map_err(|_| NumError::OutOfRange { target: "Px" })
}

/// TACTICAL resting limit `T_near + tp_offset·A_pin` (⑮ width arm: `+ w·폭`; long, short
/// mirror), toward-entry tick.
pub fn compute_tactical_price(
    side: Side,
    zone: ZoneBand,
    a_pin: f64,
    tick: Px,
    policy: &MgmtPolicy,
) -> Result<Px, NumError> {
    let offset = match policy.tp_offset_width {
        Some(width) => compute_width_distance(zone, width)?,
        None => compute_a_distance(policy.tp_offset_a, a_pin)?,
    };
    stop_outward(
        move_favourable(side, target_near(side, zone), offset)?,
        tick,
        side,
    )
}

/// D-95 TP1 cap `avg ± cap_r·R` (long +, short −), toward-entry tick (floor long, ceil short).
pub fn compute_tp1_cap_price(
    side: Side,
    avg: Px,
    r_unit: Px,
    cap_r: Rate,
    tick: Px,
) -> Result<Px, NumError> {
    let scaled = i128::from(r_unit.0.abs()) * i128::from(cap_r.0) / i128::from(E8);
    let distance = i64::try_from(scaled)
        .map(Px)
        .map_err(|_| NumError::OutOfRange { target: "Px" })?;
    stop_outward(move_favourable(side, avg, distance)?, tick, side)
}

/// The nearer-to-entry of the T1 TACTICAL price and the D-95 cap (long min, short max).
pub fn select_tp1_price(side: Side, tactical_px: Px, cap_px: Option<Px>) -> Px {
    match (side, cap_px) {
        (_, None) => tactical_px,
        (Side::Long, Some(cap)) => tactical_px.min(cap),
        (Side::Short, Some(cap)) => tactical_px.max(cap),
    }
}

/// T1_NEAR_REJECT sell limit: long `max(best_ask, c − floor_a·A_pin)`, short `min(best_bid,
/// c + floor_a·A_pin)`; without BOOK the fixed floor.
pub fn compute_near_reject_price(
    side: Side,
    close: Px,
    best_opposite: Option<Px>,
    a_pin: f64,
    tick: Px,
    policy: &MgmtPolicy,
) -> Result<Px, NumError> {
    let back = compute_a_distance(policy.near_reject.floor_a, a_pin)?;
    let floor = stop_outward(move_favourable(side, close, Px(-back.0))?, tick, side)?;
    Ok(compute_uncrossed_reduce_price(side, floor, best_opposite))
}

/// M-6 maker rule of a reducing limit of a `side` campaign: long `max(px, best_ask)`, short
/// `min(px, best_bid)` — a resting reduce never prices through the market; `best_opposite` is the
/// BOOK touch, else one tick beyond the last available 1m close (`TargetFacts::best_opposite`);
/// `None` leaves `px`. 2026-10-19: also the TACTICAL limit — a TACTICAL at a T the price already
/// passed (long 110.2 with the mark at 115) was booked as a maker at 110.2.
pub fn compute_uncrossed_reduce_price(side: Side, px: Px, best_opposite: Option<Px>) -> Px {
    match (side, best_opposite) {
        (_, None) => px,
        (Side::Long, Some(ask)) => px.max(ask),
        (Side::Short, Some(bid)) => px.min(bid),
    }
}

/// A break-type T event (CLOSE_BREAK · ACCEPT · ACCEPT(RETEST_HOLD)) of the target track is a
/// T1 break only when the sTF close sits beyond T in the campaign's direction (long: close > `hi`,
/// retest hold close > `lo`; short mirrored). LSM events carry no crossing direction: a track that
/// was approached from the far side — an episode that began before the entry, e.g. a long's
/// resistance target broken and accepted downward — emits the same kinds for a crossing against
/// the campaign, and reading it as T1 ACCEPT would ratchet `S_close` to `T.lo − ε` beyond the market.
/// Such an event (or one without its sTF bar) is `TEvent::None`; other kinds pass unchanged.
pub fn orient_t_event(side: Side, event: TEvent, bar: Option<StfBar>, zone: ZoneBand) -> TEvent {
    let beyond = |edge_long: Px, edge_short: Px| {
        bar.is_some_and(|bar| match side {
            Side::Long => bar.close > edge_long,
            Side::Short => bar.close < edge_short,
        })
    };
    let favourable = match event {
        TEvent::CloseBreak | TEvent::Accept => beyond(zone.hi, zone.lo),
        TEvent::RetestHold => beyond(zone.lo, zone.hi),
        _ => return event,
    };
    if favourable { event } else { TEvent::None }
}

/// MGMT-02 T1_NEAR_REJECT predicate: T untouched by the sTF bar ∧ `|T_near − c| ≤ arm_a·A_pin`
/// ∧ CLV `(c − low)/(high − low) ≤ clv_max` (short: `(high − c)/(high − low)`). A zero-range bar
/// has no CLV and is not a near reject. Exact integer ratio test.
pub fn evaluate_near_reject(
    side: Side,
    bar: StfBar,
    zone: ZoneBand,
    a_pin: f64,
    policy: &MgmtPolicy,
) -> Result<bool, NumError> {
    let arm = compute_a_distance(policy.near_reject.arm_a, a_pin)?;
    let near = target_near(side, zone);
    let wide = |px: Px| i128::from(px.0);
    let (untouched, distance, close_from_extreme) = match side {
        Side::Long => (
            bar.high < near,
            wide(near) - wide(bar.close),
            wide(bar.close) - wide(bar.low),
        ),
        Side::Short => (
            bar.low > near,
            wide(bar.close) - wide(near),
            wide(bar.high) - wide(bar.close),
        ),
    };
    let range = wide(bar.high) - wide(bar.low);
    if !untouched || distance > wide(arm) || range <= 0 {
        return Ok(false);
    }
    let clv_ok =
        close_from_extreme * i128::from(E8) <= i128::from(policy.near_reject.clv_max.0) * range;
    Ok(clv_ok)
}

/// `floor_to_step(qty × rate)` (exact i128, never rounds up — §5-2 수량).
pub(super) fn compute_share(qty: Qty, rate: Rate, step: Qty) -> Result<Qty, NumError> {
    let raw = i128::from(qty.0) * i128::from(rate.0) / i128::from(E8);
    let raw = i64::try_from(raw).map_err(|_| NumError::OutOfRange { target: "Qty" })?;
    floor_to_step(Qty(raw), step)
}

/// TACTICAL share of the current inventory: `1 − runner_fraction[column]`.
pub(super) fn compute_tactical_qty(
    inventory: Qty,
    column: Alignment,
    step: Qty,
    runner_fraction: &AlignmentTable<Rate>,
) -> Result<Qty, NumError> {
    let runner = runner_fraction.read(column);
    compute_share(inventory, Rate(E8 - runner.0), step)
}

/// Runner = inventory not covered by the resting TACTICAL.
pub(super) fn compute_runner_qty(input: &ManageInput) -> Result<Qty, NumError> {
    input
        .position
        .inventory
        .checked_sub(input.position.tactical_resting_qty)
}

/// Rule C keep test: long `S_cand ≥ avg + c_rt`, short `S_cand ≤ avg − c_rt`.
pub(super) fn is_rule_c_keep(side: Side, s_cand: Px, avg: Px, c_rt: Px) -> Result<bool, NumError> {
    Ok(match side {
        Side::Long => s_cand >= avg.checked_add(c_rt)?,
        Side::Short => s_cand <= avg.checked_sub(c_rt)?,
    })
}

/// A swing turned into a stop: long `swing − ε`, short `swing + ε`.
pub(super) fn compute_swing_stop(side: Side, swing: Px, eps: Px) -> Result<Px, NumError> {
    move_favourable(side, swing, Px(-eps.0))
}

/// ACCEPT floor: long `max(T.lo) − ε`, short `min(T.hi) + ε` over T and the zones accepted with
/// it (MGMT-02 한 봉 다중 관통), tick outward — the one ACCEPT/PROMOTE floor,
/// `crate::promotion::compute_accept_stop_floor`, on the farthest accepted zone.
pub(super) fn compute_accept_stop(input: &ManageInput) -> Result<Px, NumError> {
    let side = input.side;
    let target = &input.target;
    let zones = std::iter::once(target.zone).chain(target.also_accepted.iter().copied());
    let farthest = match side {
        Side::Long => zones.max_by_key(|zone| zone.lo),
        Side::Short => zones.min_by_key(|zone| zone.hi),
    }
    .unwrap_or(target.zone);
    compute_accept_stop_floor(side, farthest, target.eps, input.position.tick)
}

/// `candidate` tightens `current` (`crate::ratchet::no_retreat::more_protective_stop` semantics:
/// long higher, short lower); no current line = tighter.
pub(super) fn is_tighter(side: Side, candidate: Px, current: Option<Px>) -> bool {
    current != Some(candidate)
        && more_protective_stop(side, current, Some(candidate)) == Some(candidate)
}
