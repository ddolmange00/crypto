//! Reconciliation of fills already produced under the original, now released grant (EXEC-04).
//! The original release stays immutable; only cumulative settlement advances. This does not
//! reserve risk, issue an order, re-open a BUILD stage or carry its unused budget elsewhere.
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{Digest32, ReservationId};
use crypto_domain::num::{Money, Px, Qty};

use super::{CampaignBudget, Released, ReservationError};

/// Immutable grant and first release plus the current cumulative settlement. A read projection;
/// decoding this evidence cannot reopen a reservation or grant capital.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReleasedReservationSource {
    pub intent_hash: Digest32,
    pub target_qty: Qty,
    pub filled_qty: Qty,
    pub filled_risk: Money,
    pub first_release: Released,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) struct ReservationSettlement {
    pub(super) intent_hash: Digest32,
    pub(super) target_qty: Qty,
    pub(super) filled_qty: Qty,
    pub(super) filled_risk: Money,
    pub(super) released: Option<Released>,
}

impl CampaignBudget {
    /// Reconstruct an orphan that never had a booked fill. The original released grant stays
    /// released; all unrequested stages are forgone, so this object cannot authorize increases.
    pub fn restore_unfilled_release(
        campaign_id: crypto_domain::ids::CampaignId,
        r0_plan: Money,
        policy: super::ReservationPolicy,
        source: ReleasedReservationSource,
    ) -> Result<Self, ReservationError> {
        let r = source.first_release.reservation;
        if source.filled_qty != Qty(0)
            || source.filled_risk != Money(0)
            || r.filled_qty != Qty(0)
            || r.filled_risk != Money(0)
            || source.target_qty.0 <= 0
            || r.reserved_risk.0 <= 0
            || source.first_release.unfilled_risk != r.reserved_risk
        {
            return Err(ReservationError::InvalidSettlement {
                reservation_id: r.reservation_id,
                detail: "orphan release is not unfilled",
            });
        }
        let mut budget = Self::open(campaign_id, r0_plan, &[], policy)?;
        budget.build_ended = true;
        if let LayerKind::Build(stage) = r.kind {
            budget.stages.insert(
                stage,
                super::StageStatus::Closed(source.first_release.reason),
            );
        }
        budget.used_reservations.insert(
            r.reservation_id,
            ReservationSettlement {
                intent_hash: source.intent_hash,
                target_qty: source.target_qty,
                filled_qty: source.filled_qty,
                filled_risk: source.filled_risk,
                released: Some(source.first_release),
            },
        );
        Ok(budget)
    }

    pub fn read_released_source(&self, id: ReservationId) -> Option<ReleasedReservationSource> {
        let source = self.used_reservations.get(&id)?;
        Some(ReleasedReservationSource {
            intent_hash: source.intent_hash,
            target_qty: source.target_qty,
            filled_qty: source.filled_qty,
            filled_risk: source.filled_risk,
            first_release: source.released?,
        })
    }
    /// Immutable original approval identity and quantity, including released reservations.
    pub fn reservation_source(&self, id: ReservationId) -> Option<(Digest32, Qty)> {
        let source = self.used_reservations.get(&id)?;
        Some((source.intent_hash, source.target_qty))
    }

    /// Records a fill against an open reservation; returns its risk `q × u`.
    pub fn record_fill(
        &mut self,
        id: ReservationId,
        qty: Qty,
        u_px: Px,
    ) -> Result<Money, ReservationError> {
        if qty.0 <= 0 || u_px.0 <= 0 {
            return Err(ReservationError::NotPositive);
        }
        let reservation = *self
            .open
            .get(&id)
            .ok_or(ReservationError::UnknownReservation(id))?;
        let prior = self
            .used_reservations
            .get(&id)
            .ok_or(ReservationError::UnknownReservation(id))?;
        if prior.released.is_some() {
            return Err(ReservationError::UnknownReservation(id));
        }
        let risk = Money::notional(u_px, qty);
        let filled_qty = reservation.filled_qty.checked_add(qty)?;
        let filled_risk = reservation.filled_risk.checked_add(risk)?;
        self.apply_settled_risk(reservation.kind, reservation.filled_qty, risk)?;
        if let Some(open) = self.open.get_mut(&id) {
            open.filled_qty = filled_qty;
            open.filled_risk = filled_risk;
        }
        if let Some(prior) = self.used_reservations.get_mut(&id) {
            prior.filled_qty = filled_qty;
            prior.filled_risk = filled_risk;
        }
        Ok(risk)
    }

    /// Original terminal release evidence; later settlement never overwrites it.
    pub fn released_reservation(&self, id: ReservationId) -> Option<&Released> {
        self.used_reservations.get(&id)?.released.as_ref()
    }

    /// Settles the original order's verified cumulative fills after its release. Caller keeps
    /// the native receipts/order identity and validates individual fill conflicts. A repeated
    /// cumulative prefix is a no-op; another owner, regression, changed prefix or over-grant
    /// amount is refused before mutation. Returns only newly settled risk for accounting join.
    pub fn reconcile_released_fill(
        &mut self,
        id: ReservationId,
        intent_hash: Digest32,
        cumulative_qty: Qty,
        cumulative_risk: Money,
    ) -> Result<Money, ReservationError> {
        let prior = *self
            .used_reservations
            .get(&id)
            .ok_or(ReservationError::UnknownReservation(id))?;
        let released = prior.released.ok_or(ReservationError::InvalidSettlement {
            reservation_id: id,
            detail: "reservation is not released",
        })?;
        validate_prefix(
            id,
            &prior,
            &released,
            intent_hash,
            cumulative_qty,
            cumulative_risk,
        )?;
        if cumulative_qty == prior.filled_qty {
            return Ok(Money(0));
        }
        let risk = cumulative_risk.checked_sub(prior.filled_risk)?;
        self.apply_settled_risk(released.reservation.kind, prior.filled_qty, risk)?;
        if let Some(next) = self.used_reservations.get_mut(&id) {
            next.filled_qty = cumulative_qty;
            next.filled_risk = cumulative_risk;
        }
        Ok(risk)
    }

    fn apply_settled_risk(
        &mut self,
        kind: LayerKind,
        prior_qty: Qty,
        risk: Money,
    ) -> Result<(), ReservationError> {
        match kind {
            LayerKind::Build(_) => {
                let total = self.r_filled.checked_add(risk)?;
                if total > self.r0_plan {
                    return Err(ReservationError::FilledOverPlan {
                        risk,
                        r_filled: self.r_filled,
                        r0_plan: self.r0_plan,
                    });
                }
                self.r_filled = total;
            }
            LayerKind::Pyramid(layer) => {
                let total = self.pyramid_risk(layer).checked_add(risk)?;
                self.pyramid_risk.insert(layer, total);
                if prior_qty.0 == 0 {
                    self.adds_filled = self.adds_filled.saturating_add(1);
                }
            }
        }
        Ok(())
    }
}

fn validate_prefix(
    id: ReservationId,
    prior: &ReservationSettlement,
    released: &Released,
    intent_hash: Digest32,
    qty: Qty,
    risk: Money,
) -> Result<(), ReservationError> {
    let detail = if intent_hash != prior.intent_hash {
        Some("intent differs from the original grant")
    } else if qty < prior.filled_qty || risk < prior.filled_risk {
        Some("cumulative settlement regressed")
    } else if qty > prior.target_qty || risk > released.reservation.reserved_risk {
        Some("cumulative settlement exceeds the original grant")
    } else if qty == prior.filled_qty && risk != prior.filled_risk {
        Some("same quantity has different cumulative risk")
    } else if qty > prior.filled_qty && risk <= prior.filled_risk {
        Some("new positive fill has no positive risk")
    } else {
        None
    };
    match detail {
        Some(detail) => Err(ReservationError::InvalidSettlement {
            reservation_id: id,
            detail,
        }),
        None => Ok(()),
    }
}
