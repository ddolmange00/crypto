//! Each scenario lane's last native trend observation (the driver's lane close), read as it is:
//! one `TREND` map row per configured sTF so the desk shows the engine's own direction, health,
//! maturity and map bias beside its own calculations. Nothing is re-evaluated here.
use super::*;
use crate::replay::driver::LaneView;
use crypto_domain::num::convert::stat_to_hash_e8;
use crypto_domain::trend::Room;
use crypto_scenario::bundle::facts::TrendObservation;

pub(super) fn append_trend_rows(
    rows: &mut Rows,
    symbol: &str,
    lanes: &[LaneView<'_>],
    at: Ts,
) -> Result<(), ReadModelError> {
    for lane in lanes {
        append(
            rows,
            "map",
            build_trend_row(symbol, lane.stf, lane.trend.as_ref(), at)?,
        )?;
    }
    Ok(())
}

/// READY until the lane's next close (`valid_until`), STALE after it; UNAVAILABLE when the close
/// produced no context (gapped, refused, or no view set/price); MISSING before the first close.
fn build_trend_row(
    symbol: &str,
    stf: Tf,
    observation: Option<&TrendObservation>,
    at: Ts,
) -> Result<Value, ReadModelError> {
    let mut row = object(
        json!({"key":format!("{symbol}:{stf:?}:TREND"),"symbol":symbol,"tf":format!("{stf:?}"),"kind":"TREND"}),
    )?;
    let Some(observation) = observation else {
        row.insert("status".into(), json!("MISSING"));
        row.insert("reason".into(), json!("NO_LANE_CLOSE_SINCE_START"));
        return Ok(Value::Object(row));
    };
    if observation.tf != stf
        || observation.value.is_some_and(|context| context.tf != stf)
        || observation.valid_until <= observation.available_at
        || observation.available_at > at
    {
        return Err(refuse(
            "lane trend observation time/TF differs from its lane",
        ));
    }
    row.insert("available_at_us".into(), json!(observation.available_at.0));
    row.insert("valid_until_us".into(), json!(observation.valid_until.0));
    row.insert(
        "source_ref".into(),
        json!(format!("lane_close:{stf:?}:{}", observation.available_at.0)),
    );
    let Some(context) = observation.value else {
        row.insert("status".into(), json!("UNAVAILABLE"));
        row.insert("reason".into(), json!("NO_TREND_CONTEXT_AT_LANE_CLOSE"));
        return Ok(Value::Object(row));
    };
    let room = |room: Option<Room>| -> Result<Option<String>, ReadModelError> {
        room.map(|room| stat_to_hash_e8(room.atr_units_f64).map(|e8| e8.to_string()))
            .transpose()
            .map_err(refuse)
    };
    row.insert(
        "direction".into(),
        json!(format!("{:?}", context.direction)),
    );
    row.insert("health".into(), json!(format!("{:?}", context.health)));
    row.insert("maturity".into(), json!(format!("{:?}", context.maturity)));
    row.insert("hazard".into(), json!(format!("{:?}", context.hazard)));
    row.insert("map_bias".into(), json!(format!("{:?}", context.map_bias)));
    row.insert(
        "map_bias_source".into(),
        json!(format!("{:?}", context.map_bias_source)),
    );
    row.insert("flow".into(), json!(format!("{:?}", context.flow)));
    row.insert("near_major".into(), json!(context.location.near_major));
    row.insert(
        "room_up_atr_e8".into(),
        json!(room(context.location.room_up)?),
    );
    row.insert(
        "room_down_atr_e8".into(),
        json!(room(context.location.room_down)?),
    );
    if at > observation.valid_until {
        row.insert("status".into(), json!("STALE"));
        row.insert("reason".into(), json!("LANE_CLOSE_OVERDUE"));
    } else {
        row.insert("status".into(), json!("READY"));
    }
    Ok(Value::Object(row))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::readmodel::{AxisProjection, ReadModelState};
    use crypto_domain::trend::{
        Direction, Hazard, Health, Location, MapBias, MapBiasSource, Maturity, TrendContext,
    };

    const HOUR: i64 = 3_600_000_000;
    const CLOSE: Ts = Ts(1_791_000_000_000_000 / HOUR * HOUR);

    fn observation(value: Option<TrendContext>) -> TrendObservation {
        TrendObservation {
            tf: Tf::H1,
            value,
            available_at: CLOSE,
            valid_until: Ts(CLOSE.0 + HOUR),
        }
    }

    fn context() -> TrendContext {
        TrendContext {
            tf: Tf::H1,
            direction: Direction::Up,
            location: Location {
                room_up: Some(Room {
                    atr_units_f64: 1.25,
                    cost_units_f64: 3.0,
                }),
                room_down: None,
                near_major: true,
            },
            health: Health::Weakening,
            maturity: Maturity::Late,
            hazard: Hazard::Rising,
            map_bias: MapBias::Up,
            map_bias_source: MapBiasSource::D1,
            flow: Direction::Range,
        }
    }

    fn validate(rows: Vec<Value>) -> Result<(), String> {
        AxisProjection {
            axis: "map".into(),
            as_of_us: CLOSE.0,
            state: ReadModelState::Ready,
            reason_codes: Vec::new(),
            policy_fingerprint: "test".into(),
            ledger_ref: "test".into(),
            rows: rows
                .into_iter()
                .map(|row| object(row).map_err(|error| error.0))
                .collect::<Result<_, _>>()?,
        }
        .validate(50_000, 8 << 20)
    }

    #[test]
    fn ready_row_carries_the_native_facts_until_the_next_close() -> Result<(), String> {
        let at = Ts(CLOSE.0 + HOUR);
        let row = build_trend_row("BTC", Tf::H1, Some(&observation(Some(context()))), at)
            .map_err(|error| error.0)?;
        assert_eq!(row["key"], "BTC:H1:TREND");
        assert_eq!(row["kind"], "TREND");
        assert_eq!(row["status"], "READY");
        assert_eq!(row["direction"], "Up");
        assert_eq!(row["health"], "Weakening");
        assert_eq!(row["maturity"], "Late");
        assert_eq!(row["hazard"], "Rising");
        assert_eq!(row["map_bias"], "Up");
        assert_eq!(row["map_bias_source"], "D1");
        assert_eq!(row["flow"], "Range");
        assert_eq!(row["near_major"], true);
        assert_eq!(row["room_up_atr_e8"], "125000000");
        assert!(row["room_down_atr_e8"].is_null());
        assert_eq!(row["available_at_us"], CLOSE.0);
        assert_eq!(row["valid_until_us"], CLOSE.0 + HOUR);
        validate(vec![row])
    }

    #[test]
    fn overdue_unavailable_and_missing_lanes_say_so_instead_of_lending_old_facts()
    -> Result<(), String> {
        let late = Ts(CLOSE.0 + HOUR + 60_000_000);
        let stale = build_trend_row("BTC", Tf::H1, Some(&observation(Some(context()))), late)
            .map_err(|error| error.0)?;
        assert_eq!(stale["status"], "STALE");
        assert_eq!(stale["direction"], "Up");
        let unavailable = build_trend_row("ETH", Tf::H1, Some(&observation(None)), CLOSE)
            .map_err(|error| error.0)?;
        assert_eq!(unavailable["status"], "UNAVAILABLE");
        assert!(unavailable["direction"].is_null());
        assert_eq!(unavailable["available_at_us"], CLOSE.0);
        let missing = build_trend_row("SOL", Tf::H4, None, CLOSE).map_err(|error| error.0)?;
        assert_eq!(missing["key"], "SOL:H4:TREND");
        assert_eq!(missing["status"], "MISSING");
        assert!(missing["available_at_us"].is_null());
        validate(vec![stale, unavailable, missing])
    }

    #[test]
    fn a_mismatched_or_future_observation_refuses_the_projection() {
        let at = Ts(CLOSE.0 + HOUR);
        assert!(build_trend_row("BTC", Tf::H4, Some(&observation(Some(context()))), at).is_err());
        assert!(build_trend_row("BTC", Tf::H1, Some(&observation(None)), Ts(CLOSE.0 - 1)).is_err());
    }
}
