//! Card outcomes of the scenario replay (PLAN I26 C50-14 "카드별 산출"): per card the creation
//! facts, the TRIGGERED time and which of `T1_near` and E the confirmed 1m bars after TRIGGERED
//! reach first, or TIMEOUT after `horizon_bars` = the card's `ttl_bars` sTF bars (manifest
//! `horizon = CARD_TTL`).
//!
//! Rules: the bars read are the 1m bars opening at or after the TRIGGERED revision's decision time
//! (the close the book decided on; no bar before it). Long: E reached = `low ≤ E`, T1 reached =
//! `high ≥ T1_near`; short mirrored. Both in one bar → E (conservative, C50-14). A bar opening at
//! or after the horizon end is not read; the card is TIMEOUT at the horizon end. `T1_near` and E are
//! those of the TRIGGERED snapshot (the lines in force when the card fired). A card triggered
//! whose horizon passes the end of the window's data is OPEN (not counted as TIMEOUT); a card never
//! TRIGGERED is NOT_TRIGGERED. No fills, runner, cost or management path: a necessary-condition
//! screen, not an M verdict.
use std::collections::BTreeMap;

use crypto_domain::bar::Bar;
use crypto_domain::ids::CardId;
use crypto_domain::num::{Px, Rate, Ts};
use crypto_domain::scenario::{
    CardKind, CardVariant, ScenarioCard, ScenarioLifecycle, ScenarioRevisionKind,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, MapBiasSource, Rank};
use crypto_scenario::book::RevisionRecord;
use serde::{Deserialize, Serialize};

pub mod snapshot;
pub use snapshot::{OutcomeLineSnapshot, OutcomeTrackerSnapshot, TrackedSnapshot, TriggerSnapshot};

pub const OUTCOME_SCHEMA: &str = "crypto.v3.scenario_replay.outcome.v1";

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Outcome {
    T1,
    E,
    Timeout,
    Open,
    NotTriggered,
}

/// One card's outcome line.
#[derive(Debug, Clone, Serialize)]
pub struct OutcomeLine {
    pub schema: &'static str,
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
    /// `net_room_r` of the CREATED snapshot, e8.
    pub net_room_r_e8: i64,
    pub t1_near_e8: i64,
    pub emergency_e8: i64,
    pub triggered_at_us: Option<i64>,
    pub trigger_t1_near_e8: Option<i64>,
    pub trigger_emergency_e8: Option<i64>,
    pub horizon_end_us: Option<i64>,
    /// Last lifecycle seen in the run.
    pub last_lifecycle: ScenarioLifecycle,
    pub outcome: Outcome,
    /// Close of the deciding 1m bar, or the horizon end for TIMEOUT.
    pub outcome_at_us: Option<i64>,
}

#[derive(Debug, Clone)]
struct Tracked {
    line: OutcomeLine,
    trigger: Option<Trigger>,
    ttl_bars: u32,
}

#[derive(Debug, Clone, Copy)]
struct Trigger {
    at: Ts,
    t1_near: Px,
    emergency: Px,
    horizon_end: Ts,
}

/// Outcomes of one symbol window.
#[derive(Debug, Default)]
pub struct OutcomeTracker {
    cards: BTreeMap<CardId, Tracked>,
    /// Triggered cards without a result yet.
    pending: Vec<CardId>,
}

fn build_line(card: &ScenarioCard) -> OutcomeLine {
    OutcomeLine {
        schema: OUTCOME_SCHEMA,
        symbol: card.symbol,
        stf: card.scenario_tf,
        card_id: format!("{:016x}", card.card_id.0),
        kind: card.kind,
        variant: card.variant,
        side: card.side,
        alignment: card.alignment,
        rank: card.rank,
        map_bias_source: card.map_bias_source,
        created_at_us: card.created_at.0,
        net_room_r_e8: net_room(card.net_room_r),
        t1_near_e8: card.targets.t1_near.0,
        emergency_e8: card.emergency_px.0,
        triggered_at_us: None,
        trigger_t1_near_e8: None,
        trigger_emergency_e8: None,
        horizon_end_us: None,
        last_lifecycle: card.lifecycle,
        outcome: Outcome::NotTriggered,
        outcome_at_us: None,
    }
}

fn net_room(rate: Rate) -> i64 {
    rate.0
}

impl OutcomeTracker {
    /// Records the revisions of one step: CREATED starts a card, the first TRIGGERED snapshot
    /// starts its outcome window.
    pub fn record_revisions(&mut self, revisions: &[RevisionRecord]) -> Result<(), String> {
        for record in revisions {
            let card = &record.card;
            if record.revision.kind == ScenarioRevisionKind::Created {
                self.cards.entry(card.card_id).or_insert_with(|| Tracked {
                    line: build_line(card),
                    trigger: None,
                    ttl_bars: card.ttl_bars,
                });
            }
            let Some(tracked) = self.cards.get_mut(&card.card_id) else {
                continue;
            };
            tracked.line.last_lifecycle = card.lifecycle;
            if card.lifecycle == ScenarioLifecycle::Triggered && tracked.trigger.is_none() {
                let interval = card
                    .scenario_tf
                    .fixed_interval()
                    .ok_or("sTF has a fixed interval")?;
                let span = interval
                    .checked_mul(i64::from(tracked.ttl_bars))
                    .map_err(|error| error.to_string())?;
                let at = card.revised_at;
                let horizon_end = at.checked_add(span).map_err(|error| error.to_string())?;
                tracked.trigger = Some(Trigger {
                    at,
                    t1_near: card.targets.t1_near,
                    emergency: card.emergency_px,
                    horizon_end,
                });
                let line = &mut tracked.line;
                line.triggered_at_us = Some(at.0);
                line.trigger_t1_near_e8 = Some(card.targets.t1_near.0);
                line.trigger_emergency_e8 = Some(card.emergency_px.0);
                line.horizon_end_us = Some(horizon_end.0);
                line.outcome = Outcome::Open;
                self.pending.push(card.card_id);
            }
        }
        Ok(())
    }

    /// One confirmed 1m bar (module rules).
    pub fn apply_minute(&mut self, bar: &Bar) -> Result<(), String> {
        if self.pending.is_empty() {
            return Ok(());
        }
        let close = bar.close_time().map_err(|error| error.to_string())?;
        let cards = &mut self.cards;
        self.pending.retain(|card_id| {
            let Some(tracked) = cards.get_mut(card_id) else {
                return false;
            };
            let Some(trigger) = tracked.trigger else {
                return false;
            };
            if bar.open_time < trigger.at {
                return true;
            }
            let decided = if bar.open_time >= trigger.horizon_end {
                Some((Outcome::Timeout, trigger.horizon_end))
            } else {
                evaluate_bar(tracked.line.side, &trigger, bar).map(|outcome| (outcome, close))
            };
            match decided {
                Some((outcome, at)) => {
                    tracked.line.outcome = outcome;
                    tracked.line.outcome_at_us = Some(at.0);
                    false
                }
                None => true,
            }
        });
        Ok(())
    }

    /// The outcome lines at the end of the window's data (`data_end` = close of the last bar):
    /// pending cards whose horizon ended by then are TIMEOUT, the rest OPEN. Ordered by creation
    /// time, then card id.
    pub fn finish(mut self, data_end: Ts) -> Vec<OutcomeLine> {
        for card_id in &self.pending {
            if let Some(tracked) = self.cards.get_mut(card_id)
                && let Some(trigger) = tracked.trigger
                && trigger.horizon_end <= data_end
            {
                tracked.line.outcome = Outcome::Timeout;
                tracked.line.outcome_at_us = Some(trigger.horizon_end.0);
            }
        }
        let mut lines: Vec<OutcomeLine> = self.cards.into_values().map(|t| t.line).collect();
        lines.sort_by(|a, b| (a.created_at_us, &a.card_id).cmp(&(b.created_at_us, &b.card_id)));
        lines
    }
}

/// E first when both lines are reached in the bar.
fn evaluate_bar(side: Side, trigger: &Trigger, bar: &Bar) -> Option<Outcome> {
    let (e_hit, t1_hit) = match side {
        Side::Long => (bar.low <= trigger.emergency, bar.high >= trigger.t1_near),
        Side::Short => (bar.high >= trigger.emergency, bar.low <= trigger.t1_near),
    };
    if e_hit {
        Some(Outcome::E)
    } else if t1_hit {
        Some(Outcome::T1)
    } else {
        None
    }
}
