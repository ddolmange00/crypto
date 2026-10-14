//! Map bias, flow, alignment tag and BTC context (STRATEGY §4 STATE-03 `map_bias` · STATE-04; PLAN
//! I25 C40-08; T09 · T41 · T69 · T74 · T109). Pure functions over per-TF directions
//! ([`crate::trend::assess_trend`]) and BTC LSM states; the rank function is `crypto-scenario::rank`.
//!
//! - `map_bias` = D1 direction; D1 ∈ {RANGE, UNKNOWN, TRANSITION} → W1; W1 also → NEUTRAL.
//!   `map_bias_source` ∈ {D1, W1, RANGE, TRANSITION, TURN}, TRANSITION whenever D1 or W1 is
//!   TRANSITION (T109 input: rank row 1 then makes all four cards SECONDARY). TURN (D-1 ①,
//!   [`compute_map_bias_leaning`]): the W1 fallback held NEUTRAL because D1's EMA order and slope
//!   both lean against W1; rank reads it as TRANSITION.
//! - `flow` = 4H direction (1H and 4H cards alike).
//! - The tag is returned for every card: a 4H down flow never vetoes a long, it tags it (T09 v3).
//!
//! Decisions (canon silent or conflicting):
//! 1. W1 MISSING (T41, `None`): the bias is computed from D1 only, as if W1 had no direction.
//! 2. NEUTRAL with neither D1 nor W1 RANGE or TRANSITION (both UNKNOWN / W1 missing) has no
//!    canon source: TRANSITION is used, the conservative source (rank row 1, all cards SECONDARY)
//!    — calling unmeasured data a range would promote SB/RF to PRIMARY (rank row 2). D1 is UNKNOWN
//!    only below its EMA warm-up, which the map's D1 minimum history (365 bars) already exceeds.
//! 3. The STATE-04 clauses overlap when the card opposes a non-NEUTRAL `map_bias` and the flow is
//!    against the card (NEUTRAL by "flow 반대", AGAINST by "카드 ≠ map_bias ≠ NEUTRAL"). AGAINST
//!    wins: the STATE-04 completion test (T09 · T37 · T90) expects an AGAINST long in a 4H down
//!    market with a down map. The flow clause applies when the card follows the bias.
//! 4. Card = `map_bias` with flow TRANSITION or UNKNOWN matches no clause (WITH needs flow ∈ {same,
//!    RANGE}): NEUTRAL, the lower tag.
//! 5. BTC context: per BTC view the latest state with `available_at ≤ decision_at` counts (PIT);
//!    equal `available_at` → the later entry in the input (input order = event order). Resistance =
//!    approach `BELOW`, support = approach `ABOVE` (OBS-05 `a`). BTC cards are never adjusted.
use std::collections::BTreeMap;

use crypto_domain::ids::ViewId;
use crypto_domain::level::{ApproachSide, Grade, LsmPhase};
use crypto_domain::num::Ts;
use crypto_domain::scenario::CardKind;
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource, Rank};

/// `map_bias`, its source and `flow` of one symbol at the decision time.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MapFrame {
    pub map_bias: MapBias,
    pub map_bias_source: MapBiasSource,
    pub flow: Direction,
}

fn directional(direction: Direction) -> Option<MapBias> {
    match direction {
        Direction::Up => Some(MapBias::Up),
        Direction::Down => Some(MapBias::Down),
        Direction::Range | Direction::Transition | Direction::Unknown => None,
    }
}

/// STATE-03 `map_bias` and source; `w1 = None` = W1 MISSING (T41).
pub fn compute_map_bias(d1: Direction, w1: Option<Direction>) -> (MapBias, MapBiasSource) {
    let w1_direction = w1.unwrap_or(Direction::Unknown);
    let either = |direction| d1 == direction || w1_direction == direction;
    let transition = either(Direction::Transition);
    let (bias, source) = if let Some(bias) = directional(d1) {
        (bias, MapBiasSource::D1)
    } else if let Some(bias) = directional(w1_direction) {
        (bias, MapBiasSource::W1)
    } else if either(Direction::Range) && !transition {
        (MapBias::Neutral, MapBiasSource::Range)
    } else {
        (MapBias::Neutral, MapBiasSource::Transition)
    };
    (
        bias,
        if transition {
            MapBiasSource::Transition
        } else {
            source
        },
    )
}

/// STATE-03 `map_bias` with D-1 ① (2026-10-14 pre-shadow review L-7): when D1 has no direction
/// and the bias falls back to a directional W1 while D1's EMA order and slope both lean against
/// it (`d1_lean`, [`crate::trend::read_ema_slope_lean`]), the bias is NEUTRAL with source TURN —
/// the turn's early part, where W1 still points back. A flat or split D1 (no lean) keeps the W1
/// fallback (a real box). `d1_lean = None` is [`compute_map_bias`] exactly.
pub fn compute_map_bias_leaning(
    d1: Direction,
    d1_lean: Option<crate::trend::TrendSide>,
    w1: Option<Direction>,
) -> (MapBias, MapBiasSource) {
    use crate::trend::TrendSide;
    let (bias, source) = compute_map_bias(d1, w1);
    let fallback = directional(d1).is_none() && bias != MapBias::Neutral;
    let against = matches!(
        (bias, d1_lean),
        (MapBias::Up, Some(TrendSide::Down)) | (MapBias::Down, Some(TrendSide::Up))
    );
    if fallback && against {
        (MapBias::Neutral, MapBiasSource::Turn)
    } else {
        (bias, source)
    }
}

/// [`build_map_frame`] with the D-1 ① lean of D1 ([`compute_map_bias_leaning`]).
pub fn build_map_frame_leaning(
    d1: Direction,
    d1_lean: Option<crate::trend::TrendSide>,
    w1: Option<Direction>,
    h4: Direction,
) -> MapFrame {
    let (map_bias, map_bias_source) = compute_map_bias_leaning(d1, d1_lean, w1);
    MapFrame {
        map_bias,
        map_bias_source,
        flow: h4,
    }
}

/// `map_bias` · source from D1 / W1 and `flow` from 4H.
pub fn build_map_frame(d1: Direction, w1: Option<Direction>, h4: Direction) -> MapFrame {
    let (map_bias, map_bias_source) = compute_map_bias(d1, w1);
    MapFrame {
        map_bias,
        map_bias_source,
        flow: h4,
    }
}

const fn side_bias(side: Side) -> MapBias {
    match side {
        Side::Long => MapBias::Up,
        Side::Short => MapBias::Down,
    }
}

/// STATE-04 single rule (module decisions 3 · 4). Always a tag, never a block (T09).
pub fn evaluate_alignment(side: Side, frame: &MapFrame) -> Alignment {
    let card = side_bias(side);
    if frame.map_bias == MapBias::Neutral {
        return Alignment::Neutral;
    }
    if card != frame.map_bias {
        return Alignment::Against;
    }
    match (directional(frame.flow), frame.flow) {
        (Some(flow), _) if flow == card => Alignment::With,
        (None, Direction::Range) => Alignment::With,
        _ => Alignment::Neutral,
    }
}

/// One BTC view's LSM state as entered by a LevelEvent (STATE-04 BTC 컨텍스트).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BtcZoneState {
    pub view_id: ViewId,
    pub stf: Tf,
    pub grade: Grade,
    /// OBS-05 `a`: `BELOW` = resistance test, `ABOVE` = support test.
    pub approach: ApproachSide,
    pub phase: LsmPhase,
    /// `LevelEvent.available_at` of the event that entered `phase`.
    pub available_at: Ts,
}

/// Latest PIT state of each BTC view on `stf` that is MAJOR (module decision 5).
fn select_btc_states(states: &[BtcZoneState], stf: Tf, decision_at: Ts) -> Vec<BtcZoneState> {
    let mut latest: BTreeMap<ViewId, BtcZoneState> = BTreeMap::new();
    for state in states
        .iter()
        .filter(|state| state.stf == stf && state.available_at <= decision_at)
    {
        match latest.get(&state.view_id) {
            Some(kept) if kept.available_at > state.available_at => {}
            _ => {
                latest.insert(state.view_id, *state);
            }
        }
    }
    latest
        .into_values()
        .filter(|state| state.grade == Grade::Major)
        .collect()
}

/// T74: an alt long with BTC's same-sTF MAJOR resistance TESTING / BROKEN_PROV gets
/// `min(alignment, NEUTRAL)`; an alt short mirrors with MAJOR support. AGAINST stays AGAINST.
pub fn apply_btc_context(
    alignment: Alignment,
    side: Side,
    card_symbol: Symbol,
    card_stf: Tf,
    decision_at: Ts,
    btc: &[BtcZoneState],
) -> Alignment {
    if card_symbol == Symbol::BTC {
        return alignment;
    }
    let opposing = match side {
        Side::Long => ApproachSide::Below,
        Side::Short => ApproachSide::Above,
    };
    let pressed = select_btc_states(btc, card_stf, decision_at)
        .iter()
        .any(|state| {
            state.approach == opposing
                && matches!(state.phase, LsmPhase::Testing | LsmPhase::BrokenProv)
        });
    if pressed {
        alignment.min(Alignment::Neutral)
    } else {
        alignment
    }
}

/// T69 input of the entry intent (⚠-3): the most recent BTC view on `stf` that is MAJOR, tested as
/// support (`a = ABOVE`) and whose latest PIT state (`available_at ≤ decision_at`) is HELD.
pub fn read_btc_support_held(
    stf: Tf,
    decision_at: Ts,
    btc: &[BtcZoneState],
) -> Option<BtcZoneState> {
    select_btc_states(btc, stf, decision_at)
        .into_iter()
        .filter(|state| state.approach == ApproachSide::Above && state.phase == LsmPhase::Held)
        .max_by_key(|state| (state.available_at, state.view_id))
}

/// T69: the only SECONDARY SCOUT exception — an alt SB card while BTC's same-sTF MAJOR support is
/// HELD (PIT). `false` for PRIMARY cards (the exception concerns SECONDARY only), BTC and other
/// card kinds.
pub fn is_btc_scout_exception(
    kind: CardKind,
    rank: Rank,
    card_symbol: Symbol,
    card_stf: Tf,
    decision_at: Ts,
    btc: &[BtcZoneState],
) -> bool {
    kind == CardKind::SB
        && rank == Rank::Secondary
        && card_symbol != Symbol::BTC
        && select_btc_states(btc, card_stf, decision_at)
            .iter()
            .any(|state| state.approach == ApproachSide::Above && state.phase == LsmPhase::Held)
}
