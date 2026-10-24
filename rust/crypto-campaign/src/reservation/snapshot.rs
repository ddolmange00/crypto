//! Entire original reservation owner, including immutable releases and settled prefixes.
use super::*;
use crate::snapshot::{
    SnapshotBudget, SnapshotError, SnapshotLimits, financial, ordered_map, ordered_set, require,
};
use serde::{Deserialize, Serialize};

pub const BUDGET_SNAPSHOT_SCHEMA: &str = "crypto.v3.CampaignBudgetSnapshot.v1";

/// One BUILD grant seen by the snapshot validation (grant id, original reservation, release).
struct BuildGrant {
    id: ReservationId,
    reservation: Reservation,
    released: Option<Released>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReservationPolicySnapshot {
    pub scout: Rate,
    pub confirmation: Rate,
    pub conviction: Rate,
    pub add_risk_r: Rate,
    /// D-91 (engine v64). Absent in snapshots of the earlier engines = their `R_FILLED`; left out
    /// at `R_FILLED`, so those snapshots keep their bytes.
    #[serde(default = "rfilled_base", skip_serializing_if = "is_rfilled_base")]
    pub add_risk_base: PyramidRiskBase,
    pub add_risk_decay: Rate,
    pub max_adds: u8,
    pub cost_budget_r: Rate,
}
fn rfilled_base() -> PyramidRiskBase {
    PyramidRiskBase::RFilled
}
fn is_rfilled_base(base: &PyramidRiskBase) -> bool {
    *base == PyramidRiskBase::RFilled
}
impl From<ReservationPolicy> for ReservationPolicySnapshot {
    fn from(policy: ReservationPolicy) -> Self {
        Self {
            scout: policy.stage_split.scout,
            confirmation: policy.stage_split.confirmation,
            conviction: policy.stage_split.conviction,
            add_risk_r: policy.add_risk_r,
            add_risk_base: policy.add_risk_base,
            add_risk_decay: policy.add_risk_decay,
            max_adds: policy.max_adds,
            cost_budget_r: policy.cost_budget_r,
        }
    }
}
impl ReservationPolicySnapshot {
    fn restore(self) -> Result<ReservationPolicy, SnapshotError> {
        let policy = ReservationPolicy {
            stage_split: StageSplit {
                scout: self.scout,
                confirmation: self.confirmation,
                conviction: self.conviction,
            },
            add_risk_r: self.add_risk_r,
            add_risk_base: self.add_risk_base,
            add_risk_decay: self.add_risk_decay,
            max_adds: self.max_adds,
            cost_budget_r: self.cost_budget_r,
        };
        policy.validate().map_err(financial)?;
        Ok(policy)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub enum StageStatusSnapshot {
    Open,
    Reserved(ReservationId),
    Closed(ReleaseReason),
    Forgone,
}
impl From<StageStatus> for StageStatusSnapshot {
    fn from(status: StageStatus) -> Self {
        match status {
            StageStatus::Open => Self::Open,
            StageStatus::Reserved(id) => Self::Reserved(id),
            StageStatus::Closed(reason) => Self::Closed(reason),
            StageStatus::Forgone => Self::Forgone,
        }
    }
}
impl From<StageStatusSnapshot> for StageStatus {
    fn from(status: StageStatusSnapshot) -> Self {
        match status {
            StageStatusSnapshot::Open => Self::Open,
            StageStatusSnapshot::Reserved(id) => Self::Reserved(id),
            StageStatusSnapshot::Closed(reason) => Self::Closed(reason),
            StageStatusSnapshot::Forgone => Self::Forgone,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReservationSettlementSnapshot {
    pub intent_hash: Digest32,
    pub target_qty: Qty,
    pub filled_qty: Qty,
    pub filled_risk: Money,
    pub released: Option<Released>,
}
impl From<ReservationSettlement> for ReservationSettlementSnapshot {
    fn from(value: ReservationSettlement) -> Self {
        Self {
            intent_hash: value.intent_hash,
            target_qty: value.target_qty,
            filled_qty: value.filled_qty,
            filled_risk: value.filled_risk,
            released: value.released,
        }
    }
}
impl From<ReservationSettlementSnapshot> for ReservationSettlement {
    fn from(value: ReservationSettlementSnapshot) -> Self {
        Self {
            intent_hash: value.intent_hash,
            target_qty: value.target_qty,
            filled_qty: value.filled_qty,
            filled_risk: value.filled_risk,
            released: value.released,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CampaignBudgetSnapshot {
    pub schema: String,
    pub campaign_id: CampaignId,
    pub r0_plan: Money,
    pub policy: ReservationPolicySnapshot,
    pub stages: Vec<(EntryStage, StageStatusSnapshot)>,
    pub open: Vec<(ReservationId, Reservation)>,
    pub used_reservations: Vec<(ReservationId, ReservationSettlementSnapshot)>,
    pub r_filled: Money,
    pub pyramid_risk: Vec<(u8, Money)>,
    pub cost_spent: Money,
    pub funding_costs: Vec<(Digest32, Money)>,
    pub build_ended: bool,
    pub adds_filled: u8,
    pub continuations: Vec<ContinuationKey>,
    /// D-53 SCOUT ladder legs by grant; absent (empty) for one-leg stages, so a pre-D-53 snapshot
    /// reads unchanged and a one-leg budget writes the same bytes.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub ladder: Vec<(ReservationId, LadderGrant)>,
    /// D-57 ① budget carried into a stage; absent (empty) without a carry.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub carry: Vec<(EntryStage, Money)>,
    /// D-57 ① open SCOUT grants TRIGGERED cancelled, awaiting release; absent (empty) when none.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub carry_marked: Vec<ReservationId>,
}

impl CampaignBudget {
    pub fn capture_snapshot(&self) -> CampaignBudgetSnapshot {
        CampaignBudgetSnapshot {
            schema: BUDGET_SNAPSHOT_SCHEMA.into(),
            campaign_id: self.campaign_id,
            r0_plan: self.r0_plan,
            policy: self.policy.into(),
            stages: self
                .stages
                .iter()
                .map(|(stage, status)| (*stage, (*status).into()))
                .collect(),
            open: self.open.iter().map(|(id, value)| (*id, *value)).collect(),
            used_reservations: self
                .used_reservations
                .iter()
                .map(|(id, value)| (*id, (*value).into()))
                .collect(),
            r_filled: self.r_filled,
            pyramid_risk: self
                .pyramid_risk
                .iter()
                .map(|(layer, risk)| (*layer, *risk))
                .collect(),
            cost_spent: self.cost_spent,
            funding_costs: self
                .funding_costs
                .iter()
                .map(|(id, cost)| (*id, *cost))
                .collect(),
            build_ended: self.build_ended,
            adds_filled: self.adds_filled,
            continuations: self.continuations.iter().copied().collect(),
            ladder: self
                .ladder
                .iter()
                .map(|(id, grant)| (*id, *grant))
                .collect(),
            carry: self
                .carry
                .iter()
                .map(|(stage, amount)| (*stage, *amount))
                .collect(),
            carry_marked: self.carry_marked.iter().copied().collect(),
        }
    }

    pub fn restore_snapshot_checked(
        snapshot: CampaignBudgetSnapshot,
        limits: SnapshotLimits,
    ) -> Result<Self, SnapshotError> {
        require(
            snapshot.schema == BUDGET_SNAPSHOT_SCHEMA,
            "unknown campaign budget schema",
        )?;
        let mut budget = SnapshotBudget::new(limits)?;
        for count in [
            snapshot.stages.len(),
            snapshot.open.len(),
            snapshot.used_reservations.len(),
            snapshot.pyramid_risk.len(),
            snapshot.funding_costs.len(),
            snapshot.continuations.len(),
            snapshot.ladder.len(),
            snapshot.carry.len(),
            snapshot.carry_marked.len(),
        ] {
            budget.charge(count)?;
        }
        let policy = snapshot.policy.restore()?;
        let stages = ordered_map(snapshot.stages)?
            .into_iter()
            .map(|(stage, status)| (stage, status.into()))
            .collect::<BTreeMap<_, _>>();
        let mut restored = Self::open(
            snapshot.campaign_id,
            snapshot.r0_plan,
            &stages.keys().copied().collect::<Vec<_>>(),
            policy,
        )
        .map_err(financial)?;
        restored.stages = stages;
        restored.open = ordered_map(snapshot.open)?;
        restored.used_reservations = ordered_map(snapshot.used_reservations)?
            .into_iter()
            .map(|(id, value)| (id, value.into()))
            .collect();
        restored.r_filled = snapshot.r_filled;
        restored.pyramid_risk = ordered_map(snapshot.pyramid_risk)?;
        restored.cost_spent = snapshot.cost_spent;
        restored.funding_costs = ordered_map(snapshot.funding_costs)?;
        restored.build_ended = snapshot.build_ended;
        restored.adds_filled = snapshot.adds_filled;
        restored.continuations = ordered_set(snapshot.continuations)?;
        restored.ladder = ordered_map(snapshot.ladder)?;
        restored.carry = ordered_map(snapshot.carry)?;
        restored.carry_marked = ordered_set(snapshot.carry_marked)?;
        restored.validate_snapshot()?;
        Ok(restored)
    }

    fn validate_snapshot(&self) -> Result<(), SnapshotError> {
        require(
            self.r_filled.0 >= 0 && self.r_filled <= self.r0_plan && self.cost_spent.0 >= 0,
            "invalid cumulative campaign risk/cost",
        )?;
        require(
            self.open
                .keys()
                .all(|id| self.used_reservations.contains_key(id)),
            "open reservation has no original grant",
        )?;
        let mut filled_build = Money(0);
        let mut pyramid_risk = BTreeMap::<u8, Money>::new();
        let mut adds = 0u8;
        let mut pyramid_grants = 0usize;
        let mut build_grants = BTreeMap::<EntryStage, Vec<BuildGrant>>::new();
        for (id, source) in &self.used_reservations {
            let reservation = self.validate_source(*id, source)?;
            match reservation.kind {
                LayerKind::Build(stage) => {
                    build_grants.entry(stage).or_default().push(BuildGrant {
                        id: *id,
                        reservation,
                        released: source.released,
                    });
                    filled_build = filled_build
                        .checked_add(source.filled_risk)
                        .map_err(financial)?;
                }
                LayerKind::Pyramid(layer) => {
                    pyramid_grants = pyramid_grants
                        .checked_add(1)
                        .ok_or(SnapshotError::Invalid("PYRAMID grant count overflow"))?;
                    require(
                        (1..=2).contains(&layer) && self.build_ended,
                        "invalid PYRAMID kind/BUILD cursor",
                    )?;
                    if source.released.is_none() {
                        require(
                            reservation.reserved_risk
                                <= self.pyramid_layer_cap(layer).map_err(financial)?,
                            "open PYRAMID grant exceeds its existing BUILD risk base",
                        )?;
                    }
                    if source.filled_qty.0 > 0 {
                        let risk = pyramid_risk.entry(layer).or_insert(Money(0));
                        *risk = risk.checked_add(source.filled_risk).map_err(financial)?;
                        adds = adds.saturating_add(1);
                    }
                }
            }
        }
        self.validate_carry()?;
        let reserved_stages = self.validate_build_stages(&build_grants)?;
        for (stage, status) in &self.stages {
            match status {
                StageStatus::Open => require(
                    !self.build_ended && self.policy.stage_share(*stage).0 > 0,
                    "closed BUILD or zero-share stage became open",
                )?,
                StageStatus::Forgone => {
                    require(self.build_ended, "forgone stage before BUILD ended")?
                }
                StageStatus::Reserved(_) | StageStatus::Closed(_) => require(
                    reserved_stages.contains(stage),
                    "stage consumed without an original grant",
                )?,
            }
        }
        require(
            filled_build == self.r_filled
                && pyramid_risk == self.pyramid_risk
                && adds == self.adds_filled,
            "risk/add cursor differs from original cumulative settlements",
        )?;
        require(
            self.build_ended || self.continuations.is_empty(),
            "continuation consumed before BUILD ended",
        )?;
        // Each normal PYRAMID grant consumes one distinct continuation forever. The existing
        // protection-only orphan constructor owns just a released grant with no BUILD history
        // or continuation; its zero BUILD base cannot grant further PYRAMID risk.
        let orphan = self.r_filled == Money(0)
            && self.build_ended
            && self.open.is_empty()
            && self.used_reservations.len() == 1
            && pyramid_grants == 1
            && self.continuations.is_empty();
        require(
            orphan || self.continuations.len() == pyramid_grants,
            "continuation receipts differ from original PYRAMID grant count",
        )?;
        require(
            self.funding_costs.values().all(|cost| cost.0 >= 0),
            "negative paid funding cost",
        )?;
        let paid = self
            .funding_costs
            .values()
            .try_fold(Money(0), |sum, cost| sum.checked_add(*cost))
            .map_err(financial)?;
        require(
            paid <= self.cost_spent,
            "paid funding exceeds accumulated campaign cost",
        )?;
        let outstanding_build = self
            .open
            .values()
            .filter(|reservation| matches!(reservation.kind, LayerKind::Build(_)))
            .try_fold(Money(0), |sum, reservation| {
                sum.checked_add(reservation.unfilled_risk()?)
            })
            .map_err(financial)?;
        require(
            self.r_filled
                .checked_add(outstanding_build)
                .map_err(financial)?
                <= self.r0_plan,
            "BUILD filled and outstanding risk exceeds the original plan",
        )?;
        self.outstanding_risk().map_err(financial)?;
        Ok(())
    }

    /// Every BUILD grant against its stage (one-leg: one grant; D-53 ladder: one grant per leg,
    /// leg 1 present, leg and stage caps) and the stage status it implies. Returns the stages
    /// that hold a grant.
    fn validate_build_stages(
        &self,
        build_grants: &BTreeMap<EntryStage, Vec<BuildGrant>>,
    ) -> Result<BTreeSet<EntryStage>, SnapshotError> {
        for (id, grant) in &self.ladder {
            let kind = build_grants
                .get(&grant.stage)
                .and_then(|grants| grants.iter().find(|g| g.id == *id))
                .map(|g| g.reservation.kind);
            require(
                kind == Some(LayerKind::Build(grant.stage)) && grant.slot.is_valid(),
                "ladder leg differs from its BUILD grant or slot range",
            )?;
        }
        for (stage, grants) in build_grants {
            let cap = self
                .r0_plan
                .mul_rate(self.policy.stage_share(*stage), Rounding::Floor)
                .and_then(|cap| cap.checked_add(self.stage_carry(*stage)))
                .map_err(financial)?;
            let slots: Vec<Option<LadderSlot>> = grants
                .iter()
                .map(|grant| self.ladder.get(&grant.id).map(|g| g.slot))
                .collect();
            let any_open = grants.iter().any(|grant| grant.released.is_none());
            if slots.iter().any(Option::is_some) {
                self.validate_ladder_stage(grants, &slots, cap, any_open)?;
            } else {
                require(grants.len() == 1, "BUILD stage granted more than once")?;
                // Closed orphan projections may have no current share for this stage; their
                // original grant remains evidence and cannot create open risk.
                require(
                    !any_open || grants[0].reservation.reserved_risk <= cap,
                    "open BUILD grant exceeds its original stage share",
                )?;
            }
            let status = self.stages.get(stage);
            let expected = match grants.iter().find(|grant| grant.released.is_none()) {
                Some(first_open) => status == Some(&StageStatus::Reserved(first_open.id)),
                None => grants.iter().any(|grant| {
                    grant
                        .released
                        .is_some_and(|release| status == Some(&StageStatus::Closed(release.reason)))
                }),
            };
            require(
                expected,
                "BUILD stage status differs from original grant/release",
            )?;
        }
        Ok(build_grants.keys().copied().collect())
    }

    /// D-57 ①: a carry goes only to a planned CONFIRMATION and never exceeds the SCOUT budget; a
    /// carry mark is an open SCOUT grant.
    fn validate_carry(&self) -> Result<(), SnapshotError> {
        let scout = self
            .r0_plan
            .mul_rate(self.policy.stage_share(EntryStage::Scout), Rounding::Floor)
            .map_err(financial)?;
        require(
            self.carry.iter().all(|(stage, amount)| {
                *stage == EntryStage::Confirmation
                    && self.stages.contains_key(stage)
                    && amount.0 > 0
                    && *amount <= scout
            }),
            "carry outside CONFIRMATION or above the SCOUT budget",
        )?;
        require(
            self.carry_marked.iter().all(|id| {
                self.open
                    .get(id)
                    .is_some_and(|open| open.kind == LayerKind::Build(EntryStage::Scout))
            }),
            "carry mark is not an open SCOUT grant",
        )
    }

    /// D-53: every grant of a laddered stage is a ladder leg, legs are distinct, leg 1 exists, the
    /// shares fit one stage; while a leg is open, each open leg ≤ its leg share and all legs ≤ the
    /// stage share.
    fn validate_ladder_stage(
        &self,
        grants: &[BuildGrant],
        slots: &[Option<LadderSlot>],
        cap: Money,
        any_open: bool,
    ) -> Result<(), SnapshotError> {
        require(
            slots.iter().all(Option::is_some),
            "laddered BUILD stage has a grant outside its ladder",
        )?;
        let slots: Vec<LadderSlot> = slots.iter().flatten().copied().collect();
        let indices: BTreeSet<u8> = slots.iter().map(|slot| slot.index).collect();
        let shares: i128 = slots.iter().map(|slot| i128::from(slot.weight.0)).sum();
        require(
            indices.len() == slots.len() && indices.contains(&0) && shares <= i128::from(E8),
            "ladder legs repeat, lack leg 1 or exceed the stage",
        )?;
        if !any_open {
            return Ok(());
        }
        let mut total = Money(0);
        for (grant, slot) in grants.iter().zip(&slots) {
            let leg_cap = cap
                .mul_rate(slot.weight, Rounding::Floor)
                .map_err(financial)?;
            require(
                grant.released.is_some() || grant.reservation.reserved_risk <= leg_cap,
                "open ladder leg exceeds its original leg share",
            )?;
            total = total
                .checked_add(grant.reservation.reserved_risk)
                .map_err(financial)?;
        }
        require(
            total <= cap,
            "ladder legs exceed their original stage share",
        )
    }

    fn validate_source(
        &self,
        id: ReservationId,
        source: &ReservationSettlement,
    ) -> Result<Reservation, SnapshotError> {
        require(
            source.target_qty.0 > 0
                && source.filled_qty.0 >= 0
                && source.filled_qty <= source.target_qty
                && source.filled_risk.0 >= 0
                && (source.filled_qty.0 == 0) == (source.filled_risk.0 == 0),
            "invalid cumulative grant quantity/risk",
        )?;
        let reservation = match source.released {
            Some(release) => {
                require(!self.open.contains_key(&id), "released grant became open")?;
                require(
                    release.reservation.filled_qty <= source.filled_qty
                        && release.reservation.filled_risk <= source.filled_risk,
                    "released settlement cursor regressed",
                )?;
                require(
                    release.reservation.filled_qty != source.filled_qty
                        || release.reservation.filled_risk == source.filled_risk,
                    "same released quantity changed risk",
                )?;
                require(
                    release.unfilled_risk
                        == release.reservation.unfilled_risk().map_err(financial)?,
                    "immutable release remainder differs",
                )?;
                release.reservation
            }
            None => {
                let open = self.open.get(&id).ok_or(SnapshotError::Invalid(
                    "unreleased grant lost its open reservation",
                ))?;
                require(
                    open.filled_qty == source.filled_qty && open.filled_risk == source.filled_risk,
                    "open reservation differs from its cumulative cursor",
                )?;
                *open
            }
        };
        require(
            reservation.reservation_id == id
                && reservation.reserved_risk.0 > 0
                && reservation.filled_qty.0 >= 0
                && reservation.filled_qty <= source.target_qty
                && reservation.filled_risk.0 >= 0
                && source.filled_risk <= reservation.reserved_risk
                && (reservation.filled_qty.0 == 0) == (reservation.filled_risk.0 == 0),
            "invalid original reservation identity/risk",
        )?;
        Ok(reservation)
    }
}
