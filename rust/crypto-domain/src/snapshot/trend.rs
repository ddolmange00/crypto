//! Trend room statistics have stat-e8 display wires; checkpoints retain their original bits.
use super::float_bits;
use crate::error::{ContractError, ensure};
use crate::time::Tf;
use crate::trend::{
    Direction, Hazard, Health, Location, MapBias, MapBiasSource, Maturity, Room, TrendContext,
};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RoomSnapshot {
    #[serde(with = "float_bits")]
    pub atr_units_bits: u64,
    #[serde(with = "float_bits")]
    pub cost_units_bits: u64,
}

impl RoomSnapshot {
    fn capture(r: Room) -> Self {
        Self {
            atr_units_bits: r.atr_units_f64.to_bits(),
            cost_units_bits: r.cost_units_f64.to_bits(),
        }
    }
    fn restore_checked(self) -> Result<Room, ContractError> {
        let atr = f64::from_bits(self.atr_units_bits);
        let cost = f64::from_bits(self.cost_units_bits);
        ensure(
            atr.is_finite() && atr >= 0.0 && cost.is_finite() && cost >= 0.0,
            "RoomSnapshot",
            "room distances are finite and nonnegative",
        )?;
        Ok(Room {
            atr_units_f64: atr,
            cost_units_f64: cost,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrendContextSnapshot {
    pub tf: Tf,
    pub direction: Direction,
    pub room_up: Option<RoomSnapshot>,
    pub room_down: Option<RoomSnapshot>,
    pub near_major: bool,
    pub health: Health,
    pub maturity: Maturity,
    pub hazard: Hazard,
    pub map_bias: MapBias,
    pub map_bias_source: MapBiasSource,
    pub flow: Direction,
}

impl TrendContextSnapshot {
    pub fn capture(c: &TrendContext) -> Self {
        Self {
            tf: c.tf,
            direction: c.direction,
            room_up: c.location.room_up.map(RoomSnapshot::capture),
            room_down: c.location.room_down.map(RoomSnapshot::capture),
            near_major: c.location.near_major,
            health: c.health,
            maturity: c.maturity,
            hazard: c.hazard,
            map_bias: c.map_bias,
            map_bias_source: c.map_bias_source,
            flow: c.flow,
        }
    }
    pub fn restore_checked(self) -> Result<TrendContext, ContractError> {
        Ok(TrendContext {
            tf: self.tf,
            direction: self.direction,
            location: Location {
                room_up: self
                    .room_up
                    .map(RoomSnapshot::restore_checked)
                    .transpose()?,
                room_down: self
                    .room_down
                    .map(RoomSnapshot::restore_checked)
                    .transpose()?,
                near_major: self.near_major,
            },
            health: self.health,
            maturity: self.maturity,
            hazard: self.hazard,
            map_bias: self.map_bias,
            map_bias_source: self.map_bias_source,
            flow: self.flow,
        })
    }
}
