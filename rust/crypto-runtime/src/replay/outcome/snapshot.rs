//! Exact outcome owner memory. Future horizon endpoints are expected; observed trigger/result
//! times remain bounded by the cut. Artifact/ledger binding belongs to the enclosing snapshot.
use super::*;
use crypto_domain::ids::encode_u64_id;
use crypto_domain::level::is_scenario_tf;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

pub const OUTCOME_SNAPSHOT_SCHEMA: &str = "crypto.v3.OutcomeTrackerSnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OutcomeLineSnapshot {
    pub schema: String,
    pub symbol: Symbol,
    pub stf: Tf,
    pub card_id: String,
    pub kind: CardKind,
    pub variant: CardVariant,
    pub side: Side,
    pub alignment: Alignment,
    pub rank: Rank,
    pub map_bias_source: MapBiasSource,
    pub created_at_us: i64,
    pub net_room_r_e8: i64,
    pub t1_near_e8: i64,
    pub emergency_e8: i64,
    pub triggered_at_us: Option<i64>,
    pub trigger_t1_near_e8: Option<i64>,
    pub trigger_emergency_e8: Option<i64>,
    pub horizon_end_us: Option<i64>,
    pub last_lifecycle: ScenarioLifecycle,
    pub outcome: Outcome,
    pub outcome_at_us: Option<i64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TriggerSnapshot {
    pub at: Ts,
    pub t1_near: Px,
    pub emergency: Px,
    pub horizon_end: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrackedSnapshot {
    pub card_id: CardId,
    pub line: OutcomeLineSnapshot,
    pub trigger: Option<TriggerSnapshot>,
    pub ttl_bars: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OutcomeTrackerSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub cards: Vec<TrackedSnapshot>,
    /// Native insertion/retention order, not sorted by card identity.
    pub pending: Vec<CardId>,
}

impl OutcomeLineSnapshot {
    fn capture(line: &OutcomeLine) -> Self {
        Self {
            schema: line.schema.into(),
            symbol: line.symbol,
            stf: line.stf,
            card_id: line.card_id.clone(),
            kind: line.kind,
            variant: line.variant,
            side: line.side,
            alignment: line.alignment,
            rank: line.rank,
            map_bias_source: line.map_bias_source,
            created_at_us: line.created_at_us,
            net_room_r_e8: line.net_room_r_e8,
            t1_near_e8: line.t1_near_e8,
            emergency_e8: line.emergency_e8,
            triggered_at_us: line.triggered_at_us,
            trigger_t1_near_e8: line.trigger_t1_near_e8,
            trigger_emergency_e8: line.trigger_emergency_e8,
            horizon_end_us: line.horizon_end_us,
            last_lifecycle: line.last_lifecycle,
            outcome: line.outcome,
            outcome_at_us: line.outcome_at_us,
        }
    }

    fn restore(self) -> OutcomeLine {
        OutcomeLine {
            schema: OUTCOME_SCHEMA,
            symbol: self.symbol,
            stf: self.stf,
            card_id: self.card_id,
            kind: self.kind,
            variant: self.variant,
            side: self.side,
            alignment: self.alignment,
            rank: self.rank,
            map_bias_source: self.map_bias_source,
            created_at_us: self.created_at_us,
            net_room_r_e8: self.net_room_r_e8,
            t1_near_e8: self.t1_near_e8,
            emergency_e8: self.emergency_e8,
            triggered_at_us: self.triggered_at_us,
            trigger_t1_near_e8: self.trigger_t1_near_e8,
            trigger_emergency_e8: self.trigger_emergency_e8,
            horizon_end_us: self.horizon_end_us,
            last_lifecycle: self.last_lifecycle,
            outcome: self.outcome,
            outcome_at_us: self.outcome_at_us,
        }
    }
}

fn require(holds: bool, rule: &'static str) -> Result<(), String> {
    if holds {
        Ok(())
    } else {
        Err(format!("outcome snapshot: {rule}"))
    }
}

fn validate_tracked(card: &TrackedSnapshot, at: Ts) -> Result<(), String> {
    let line = &card.line;
    require(
        line.schema == OUTCOME_SCHEMA
            && line.card_id == encode_u64_id(card.card_id.0)
            && is_scenario_tf(line.stf)
            && line.kind == line.variant.kind()
            && line.kind.side() == line.side,
        "line identity/schema differs",
    )?;
    require(
        card.ttl_bars > 0 && line.created_at_us <= at.0,
        "invalid creation facts",
    )?;
    match card.trigger {
        None => require(
            line.triggered_at_us.is_none()
                && line.trigger_t1_near_e8.is_none()
                && line.trigger_emergency_e8.is_none()
                && line.horizon_end_us.is_none()
                && line.outcome_at_us.is_none()
                && line.outcome == Outcome::NotTriggered
                && line.last_lifecycle != ScenarioLifecycle::Triggered,
            "untriggered native state differs",
        )?,
        Some(trigger) => {
            let interval = line
                .stf
                .fixed_interval()
                .ok_or("outcome snapshot: nonfixed sTF")?;
            let span = interval
                .checked_mul(i64::from(card.ttl_bars))
                .map_err(|e| e.to_string())?;
            let horizon = trigger.at.checked_add(span).map_err(|e| e.to_string())?;
            let minute = Tf::M1
                .fixed_interval()
                .ok_or("outcome snapshot: nonfixed minute")?
                .0;
            require(
                trigger.at.0 >= line.created_at_us
                    && trigger.at <= at
                    && trigger.horizon_end == horizon
                    && line.triggered_at_us == Some(trigger.at.0)
                    && line.trigger_t1_near_e8 == Some(trigger.t1_near.0)
                    && line.trigger_emergency_e8 == Some(trigger.emergency.0)
                    && line.horizon_end_us == Some(horizon.0),
                "trigger line/horizon/PIT differs",
            )?;
            match (line.outcome, line.outcome_at_us) {
                (Outcome::Open, None) => (),
                (Outcome::Timeout, Some(result)) => require(
                    result == horizon.0 && result <= at.0,
                    "timeout result differs from admitted horizon",
                )?,
                (Outcome::E | Outcome::T1, Some(result)) => require(
                    result
                        .checked_sub(minute)
                        .is_some_and(|open| open >= trigger.at.0 && open < horizon.0)
                        && result <= at.0
                        && Tf::M1.is_bar_open(Ts(result)).unwrap_or(false),
                    "deciding minute result outside trigger/horizon/cut",
                )?,
                _ => return Err("outcome snapshot: triggered native status differs".into()),
            }
        }
    }
    Ok(())
}

impl OutcomeTracker {
    pub fn capture_snapshot_checked(&self, at: Ts) -> Result<OutcomeTrackerSnapshot, String> {
        let snapshot = OutcomeTrackerSnapshot {
            schema: OUTCOME_SNAPSHOT_SCHEMA.into(),
            captured_at: at,
            cards: self
                .cards
                .iter()
                .map(|(card_id, tracked)| TrackedSnapshot {
                    card_id: *card_id,
                    line: OutcomeLineSnapshot::capture(&tracked.line),
                    trigger: tracked.trigger.map(|trigger| TriggerSnapshot {
                        at: trigger.at,
                        t1_near: trigger.t1_near,
                        emergency: trigger.emergency,
                        horizon_end: trigger.horizon_end,
                    }),
                    ttl_bars: tracked.ttl_bars,
                })
                .collect(),
            pending: self.pending.clone(),
        };
        for card in &snapshot.cards {
            validate_tracked(card, at)?;
        }
        Ok(snapshot)
    }

    pub fn restore_snapshot_checked(
        snapshot: OutcomeTrackerSnapshot,
        symbol: Symbol,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, String> {
        require(
            snapshot.schema == OUTCOME_SNAPSHOT_SCHEMA && snapshot.captured_at == at,
            "schema/cut differs",
        )?;
        let entries = snapshot.cards.len().checked_add(snapshot.pending.len());
        let bytes = snapshot
            .cards
            .iter()
            .try_fold(snapshot.schema.len(), |sum, card| {
                sum.checked_add(card.line.schema.len())?
                    .checked_add(card.line.card_id.len())
            });
        require(
            entries.is_some_and(|n| n <= limits.max_entries)
                && bytes.is_some_and(|n| n <= limits.max_string_bytes),
            "caller limits exceeded",
        )?;
        require(
            snapshot
                .cards
                .windows(2)
                .all(|pair| pair[0].card_id < pair[1].card_id),
            "cards unordered or duplicated",
        )?;
        let pending: BTreeSet<_> = snapshot.pending.iter().copied().collect();
        require(
            pending.len() == snapshot.pending.len(),
            "duplicate pending card",
        )?;
        let mut cards = BTreeMap::new();
        let mut expected = BTreeSet::new();
        for card in snapshot.cards {
            require(card.line.symbol == symbol, "foreign symbol")?;
            validate_tracked(&card, at)?;
            if card.line.outcome == Outcome::Open {
                expected.insert(card.card_id);
            }
            cards.insert(
                card.card_id,
                Tracked {
                    line: card.line.restore(),
                    ttl_bars: card.ttl_bars,
                    trigger: card.trigger.map(|trigger| Trigger {
                        at: trigger.at,
                        t1_near: trigger.t1_near,
                        emergency: trigger.emergency,
                        horizon_end: trigger.horizon_end,
                    }),
                },
            );
        }
        require(
            pending == expected,
            "pending membership differs from open cards",
        )?;
        Ok(Self {
            cards,
            pending: snapshot.pending,
        })
    }
}
