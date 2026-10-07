//! Exact book owners at a completed cut. The enclosing checkpoint authenticates history and
//! package bodies; restoring a DTO does not admit a strategy or create an execution grant.
mod card;
mod validate;
pub use card::{AnchorSnapshot, BookCardSnapshot, GateSnapshot};

use super::*;
use crypto_domain::snapshot::{ScenarioCardSnapshot, SnapshotLimits};
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.ScenarioBookSnapshot.v1";

fn require(ok: bool, rule: &'static str) -> Result<(), BookError> {
    if ok { Ok(()) } else { Err(input_error(rule)) }
}

fn ordered_map<K: Ord, V>(values: Vec<(K, V)>) -> Result<BTreeMap<K, V>, BookError> {
    require(
        values.windows(2).all(|w| w[0].0 < w[1].0),
        "snapshot keys strictly ordered",
    )?;
    Ok(values.into_iter().collect())
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioBookSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub last_step: Option<Ts>,
    pub cards: Vec<BookCardSnapshot>,
    pub consumed: Vec<(LevelTrackId, Vec<(ConsumeKey, Ts)>)>,
    pub last_created: Vec<((LevelTrackId, CardKind), Ts)>,
    pub firings: Vec<BranchFiring>,
    pub seen: Vec<LevelEventKey>,
}

impl ScenarioBook {
    pub fn capture_snapshot(&self, at: Ts) -> Result<ScenarioBookSnapshot, BookError> {
        require(
            self.last_step.is_none_or(|t| t <= at),
            "future scenario book cut",
        )?;
        Ok(ScenarioBookSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            last_step: self.last_step,
            cards: self.cards.values().map(BookCardSnapshot::capture).collect(),
            consumed: self
                .consumed
                .iter()
                .map(|(track, keys)| (*track, keys.iter().map(|(k, t)| (*k, *t)).collect()))
                .collect(),
            last_created: self.last_created.iter().map(|(k, t)| (*k, *t)).collect(),
            firings: self.firings.clone(),
            seen: self.seen.iter().copied().collect(),
        })
    }

    pub fn restore_snapshot_checked(
        s: ScenarioBookSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, BookError> {
        require(
            s.schema == SCHEMA && s.captured_at == at && s.last_step.is_none_or(|t| t <= at),
            "scenario snapshot schema/cut differs",
        )?;
        let count = [
            s.cards.len(),
            s.consumed.len(),
            s.last_created.len(),
            s.firings.len(),
            s.seen.len(),
        ]
        .into_iter()
        .chain(s.consumed.iter().map(|(_, keys)| keys.len()))
        .try_fold(0usize, |n, k| n.checked_add(k));
        require(
            limits.max_entries > 0
                && limits.max_string_bytes > 0
                && count.is_some_and(|n| n <= limits.max_entries),
            "scenario snapshot allocation bound",
        )?;
        require(
            s.seen.windows(2).all(|w| w[0] < w[1]),
            "duplicate/unordered seen events",
        )?;
        let mut cards = Vec::with_capacity(s.cards.len());
        for entry in s.cards {
            let card = entry.restore(s.last_step.unwrap_or(at), limits)?;
            cards.push((card.card.card_id, card));
        }
        let book = Self {
            cards: ordered_map(cards)?,
            consumed: ordered_map(
                s.consumed
                    .into_iter()
                    .map(|(track, keys)| Ok((track, ordered_map(keys)?)))
                    .collect::<Result<_, BookError>>()?,
            )?,
            last_created: ordered_map(s.last_created)?,
            firings: s.firings,
            seen: s.seen.into_iter().collect(),
            last_step: s.last_step,
        };
        validate::book(&book, at)?;
        Ok(book)
    }
}
