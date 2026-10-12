//! ② Location (STATE-01 ②): room to the nearest MAJOR view above and below the reference price, in
//! `ATR_TF` units and in round-trip-cost units, and `near_major`.
//!
//! Decisions (canon silent):
//! - an obstacle is a view with `grade = MAJOR` and `blocking` (a non-blocking view is not an
//!   obstacle, OBS-04 blocking table); the nearest above = views with `hi > price`, distance
//!   `max(0, lo − price)`; below = views with `lo < price`, distance `max(0, price − hi)` — a view
//!   containing the price is at distance 0 on both sides (the `targets` active-level convention);
//! - `near_major` looks at the MAJOR view that opposes the structure side (up: above, down: below);
//!   without a side there is no opposing zone and it is `false`. The bound `map.near_major · A_s`
//!   converts with ceil (ARCHITECTURE §5-2 buffers ceil) and the distance compares exactly;
//! - the round-trip cost is an input price distance (the cost model is §9 EXEC-00, not the map's).
use crypto_domain::ids::ViewId;
use crypto_domain::level::{Grade, ZoneView};
use crypto_domain::num::{Px, Rounding};
use crypto_domain::trend::{Location, Room};

use super::{TrendError, TrendSide};
use crate::policy::MapPolicy;

/// Inputs of one location reading.
#[derive(Debug, Clone, Copy)]
pub struct LocationInput<'a> {
    /// sTF views at the decision time (`ViewSet.views[..].view`).
    pub views: &'a [ZoneView],
    pub price: Px,
    /// `A_s` of the view set (`near_major` bound).
    pub a_s: f64,
    /// ATR of the TF the room is expressed in (`A_s` for the card sTF).
    pub atr_tf: f64,
    /// Round-trip cost as a price distance, > 0.
    pub round_trip_cost: Px,
    /// Structure side (`StructureState::side`).
    pub side: Option<TrendSide>,
}

pub fn compute_location(
    input: &LocationInput<'_>,
    map: &MapPolicy,
) -> Result<Location, TrendError> {
    let usable = |value: f64| value.is_finite() && value > 0.0;
    if !usable(input.a_s) || !usable(input.atr_tf) || input.round_trip_cost.0 <= 0 {
        return Err(TrendError::Input {
            rule: "A_s and ATR_TF are finite and > 0, the round-trip cost is > 0",
        });
    }
    // STATE-01 ② "가장 가까운 MAJOR 구역" = MAJOR ∧ blocking views (D-46): under D-45 the MAJOR
    // non-blocking views (period levels, VP nodes, single D1 pivots) are dense enough to make
    // `near_major` almost always true, so only the obstacle set counts.
    let majors = || {
        input
            .views
            .iter()
            .filter(|view| view.grade == Grade::Major && view.blocking)
    };
    let price = input.price.0;
    let up = majors()
        .filter(|view| view.hi.0 > price)
        .map(|view| (view.lo.0 - price).max(0))
        .min();
    let down = majors()
        .filter(|view| view.lo.0 < price)
        .map(|view| (price - view.hi.0).max(0))
        .min();
    let bound = Px::from_stat(map.near_major.to_f64() * input.a_s, Rounding::Ceil)?;
    let opposing = match input.side {
        Some(TrendSide::Up) => up,
        Some(TrendSide::Down) => down,
        None => None,
    };
    let room = |distance: i64| Room {
        atr_units_f64: Px(distance).to_f64() / input.atr_tf,
        cost_units_f64: Px(distance).to_f64() / input.round_trip_cost.to_f64(),
    };
    Ok(Location {
        room_up: up.map(room),
        room_down: down.map(room),
        near_major: opposing.is_some_and(|distance| distance <= bound.0),
    })
}

/// The view holding the defending swing price (STATE-01 ⑤ "추세를 방어하는 마지막 HL/LH 구역"),
/// whose LSM phase feeds [`super::DefenseZoneState`]; on a shared edge the lower view.
pub fn select_defense_view(views: &[ZoneView], swing_price: Px) -> Option<ViewId> {
    views
        .iter()
        .filter(|view| view.lo <= swing_price && swing_price <= view.hi)
        .min_by_key(|view| view.lo)
        .map(|view| view.view_id)
}
