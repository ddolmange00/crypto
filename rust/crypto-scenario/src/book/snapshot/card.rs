use super::*;
use crate::risk_geometry::{GateReading, PriceE16, RoomVerdict};
use crypto_domain::num::{Money, Px, Rate};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AnchorSnapshot {
    pub lo: Px,
    pub hi: Px,
    pub eps: Px,
    #[serde(with = "crypto_domain::snapshot::float_bits")]
    pub a_bits: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GateSnapshot {
    pub reference_px: Px,
    pub thesis_px: Px,
    pub emergency_px: Px,
    pub t1_near: Px,
    pub order_limit: Px,
    pub reading_entry: Px,
    pub reading_emergency: Px,
    pub reading_t1: Px,
    pub u: Money,
    pub target: Money,
    pub cost: Money,
    pub net_room_r: Option<Rate>,
    pub verdict: RoomVerdict,
}

impl GateSnapshot {
    fn capture(g: &CardGate) -> Self {
        Self {
            reference_px: g.reference_px,
            thesis_px: g.thesis_px,
            emergency_px: g.emergency_px,
            t1_near: g.t1_near,
            order_limit: g.order_limit,
            reading_entry: g.reading.entry,
            reading_emergency: g.reading.emergency,
            reading_t1: g.reading.t1_near,
            u: Money(g.reading.u.0),
            target: Money(g.reading.target.0),
            cost: Money(g.reading.cost.0),
            net_room_r: g.reading.net_room_r,
            verdict: g.reading.verdict,
        }
    }
    fn restore(self) -> CardGate {
        CardGate {
            reference_px: self.reference_px,
            thesis_px: self.thesis_px,
            emergency_px: self.emergency_px,
            t1_near: self.t1_near,
            order_limit: self.order_limit,
            reading: GateReading {
                entry: self.reading_entry,
                emergency: self.reading_emergency,
                t1_near: self.reading_t1,
                u: PriceE16(self.u.0),
                target: PriceE16(self.target.0),
                cost: PriceE16(self.cost.0),
                net_room_r: self.net_room_r,
                verdict: self.verdict,
            },
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BookCardSnapshot {
    pub card: ScenarioCardSnapshot,
    pub package_review: Option<PackageReviewRecord>,
    pub created_by: LevelEventKey,
    pub pair: Option<CardId>,
    pub consume: ConsumeKey,
    pub anchor: AnchorSnapshot,
    pub gate: GateSnapshot,
    pub stage_plan: Vec<StagePlanEntry>,
    pub target_plan: TargetPlan,
    pub filled: Vec<EntryStage>,
    pub triggered_by: Option<LevelEventKey>,
    pub scout_unconfirmed: bool,
    pub management_changed_at: Option<Ts>,
    /// D-6 ⓑ (engine v63); absent in older snapshots.
    #[serde(default)]
    pub first_fill_at: Option<Ts>,
}

impl BookCardSnapshot {
    pub(super) fn capture(e: &BookCard) -> Self {
        Self {
            card: ScenarioCardSnapshot::capture(&e.card),
            package_review: e.package_review.clone(),
            created_by: e.created_by,
            pair: e.pair,
            consume: e.consume,
            anchor: AnchorSnapshot {
                lo: e.anchor.lo,
                hi: e.anchor.hi,
                eps: e.anchor.eps,
                a_bits: e.anchor.a.to_bits(),
            },
            gate: GateSnapshot::capture(&e.gate),
            stage_plan: e.stage_plan.clone(),
            target_plan: e.target_plan,
            filled: e.filled.iter().copied().collect(),
            triggered_by: e.triggered_by,
            scout_unconfirmed: e.scout_unconfirmed,
            management_changed_at: e.management_changed_at,
            first_fill_at: e.first_fill_at,
        }
    }
    pub(super) fn restore(self, at: Ts, limits: SnapshotLimits) -> Result<BookCard, BookError> {
        require(
            self.filled.len() <= limits.max_entries
                && self.stage_plan.len() <= limits.max_entries
                && self.filled.windows(2).all(|w| w[0] < w[1]),
            "book card allocation/filled order",
        )?;
        require(
            self.first_fill_at
                .is_none_or(|first| first <= at && !self.filled.is_empty()),
            "book card first fill",
        )?;
        let e = BookCard {
            card: self.card.restore_checked_with_limits(limits)?,
            package_review: self.package_review,
            created_by: self.created_by,
            pair: self.pair,
            consume: self.consume,
            anchor: AnchorGeometry {
                lo: self.anchor.lo,
                hi: self.anchor.hi,
                eps: self.anchor.eps,
                a: f64::from_bits(self.anchor.a_bits),
            },
            gate: self.gate.restore(),
            stage_plan: self.stage_plan,
            target_plan: self.target_plan,
            filled: self.filled.into_iter().collect(),
            triggered_by: self.triggered_by,
            scout_unconfirmed: self.scout_unconfirmed,
            management_changed_at: self.management_changed_at,
            first_fill_at: self.first_fill_at,
        };
        validate::card(&e, at, limits)?;
        Ok(e)
    }
}
