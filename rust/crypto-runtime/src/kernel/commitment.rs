//! Current shared-capital commitments from original grants and the native accounting owner.
//! No approval, fill, risk budget, cash flow or historical receipt is changed here.
use std::collections::BTreeMap;

use crypto_campaign::feasibility::{
    IsolatedPosition, MaintenanceTerms, MarginClaim, compute_margin_claim, liq_feasible,
};
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{Digest32, LayerId, ReservationId};
use crypto_domain::num::{Money, Px, Qty, Ts};
use crypto_shadow::limit_policy::{LimitAction, LimitStep, SweepReplan};
use crypto_shadow::order_source::WorkingOrderSourceFields;
use serde::{Deserialize, Serialize};

use super::state::{CampaignState, StageOrder};
use super::{KernelConfig, KernelError};

/// Captured only after the original native grant succeeds. IDs, terms and L* never change.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GrantedMarginSource {
    pub reservation_id: ReservationId,
    pub layer_id: LayerId,
    pub approval_intent_hash: Digest32,
    pub kind: LayerKind,
    pub target_qty: Qty,
    pub limit_px: Px,
    pub emergency_px: Px,
    pub u_px: Px,
    pub leverage: u32,
    pub margin: Money,
    pub expected_fees: Money,
}

impl GrantedMarginSource {
    pub fn claim(&self) -> MarginClaim {
        MarginClaim {
            margin: self.margin,
            expected_fees: self.expected_fees,
        }
    }
}

/// One bounded source per original reservation, never a per-tick position history.
/// Retired sources remain available for native late-fill reconciliation and checkpoint proof.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GrantedMarginBook {
    pub source_limit: usize,
    pub sources: BTreeMap<ReservationId, GrantedMarginSource>,
    /// Only the latest successful native T97 amendment, at most one per original source.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub execution_terms: BTreeMap<ReservationId, CertifiedExecutionTerms>,
}

impl GrantedMarginBook {
    pub fn new(source_limit: usize) -> Result<Self, KernelError> {
        if source_limit == 0 {
            return Err(invalid("zero margin source budget"));
        }
        Ok(Self {
            source_limit,
            sources: BTreeMap::new(),
            execution_terms: BTreeMap::new(),
        })
    }

    pub fn register(&mut self, source: GrantedMarginSource) -> Result<(), KernelError> {
        if let Some(original) = self.sources.get(&source.reservation_id) {
            return if *original == source {
                Ok(())
            } else {
                Err(invalid("original margin source changed"))
            };
        }
        if self.sources.len() >= self.source_limit {
            return Err(invalid("margin source budget exhausted"));
        }
        self.sources.insert(source.reservation_id, source);
        Ok(())
    }
}

/// Current execution facts certified before the campaign's first fill. The original grant,
/// L*, intent, reservation and R0 are not amended. Joint facts are retained at their actual cut;
/// recovery checks this certificate rather than evaluating a new market observation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CertifiedExecutionTerms {
    pub native_intent_hash: Digest32,
    pub certified_at: Ts,
    pub sweep_basis: Px,
    pub target_qty: Qty,
    pub emergency_px: Px,
    pub u_px: Px,
    pub joint_qty: Qty,
    pub joint_cost: Money,
    pub joint_emergency: Px,
    pub liquidation_buffer: Px,
    /// D-57 ② touch re-peg resize (`certify_touch_resize`): E unchanged, quantity re-sized with the
    /// new `u(P)` within the granted quantity (E-6: down or back up, `q·u` never above the grant),
    /// allowed after the campaign's first fill because risk at E stays within the approval.
    /// Absent (`false`) on a T97 sweep certificate.
    #[serde(default, skip_serializing_if = "is_false")]
    pub touch: bool,
    pub margin: Money,
    pub expected_fees: Money,
}

#[derive(Clone, Copy)]
pub struct CurrentExecutionTerms {
    pub target_qty: Qty,
    pub emergency_px: Px,
    pub u_px: Px,
}

impl GrantedMarginBook {
    pub fn current_terms(&self, source: &GrantedMarginSource) -> CurrentExecutionTerms {
        self.execution_terms.get(&source.reservation_id).map_or(
            CurrentExecutionTerms {
                target_qty: source.target_qty,
                emergency_px: source.emergency_px,
                u_px: source.u_px,
            },
            |terms| CurrentExecutionTerms {
                target_qty: terms.target_qty,
                emergency_px: terms.emergency_px,
                u_px: terms.u_px,
            },
        )
    }
}

/// E is frozen after any actual campaign fill, including orphan/closed native owners.
/// A legacy grant cannot be certified by guessing its original leverage or economic terms.
pub fn may_replan(c: &CampaignState, order: &StageOrder) -> bool {
    order.order.booked().0 == 0
        && c.opened_at.is_none()
        && !c.ledger.layer_books().any(|layer| layer.filled_qty.0 > 0)
        && order.margin_source.is_some_and(|source| {
            c.margin_sources
                .as_ref()
                .and_then(|book| book.sources.get(&order.reservation_id))
                == Some(&source)
        })
}

pub struct SweepCertification {
    pub replan: SweepReplan,
    pub u_px: Px,
    pub sweep_basis: Px,
    pub at: Ts,
    pub joint_position: IsolatedPosition,
    pub joint_emergency: Px,
    pub liquidation_buffer: Px,
}

/// Certify existing room/sizing output at the original L*, without a new capital approval.
pub fn assess_sweep_terms(
    c: &CampaignState,
    order: &StageOrder,
    input: SweepCertification,
    config: &KernelConfig,
) -> Result<CertifiedExecutionTerms, KernelError> {
    if !may_replan(c, order)
        || validate_sources(c).is_err()
        || input.at < order.posted_at
        || input.joint_position.side != c.side
    {
        return Err(invalid(
            "T97 requires an authenticated, never-filled original owner",
        ));
    }
    let source = order
        .margin_source
        .ok_or_else(|| invalid("T97 source missing"))?;
    let original_native = order.order.capture_source(input.at).map_err(invalid)?;
    let current_certificate = c
        .margin_sources
        .as_ref()
        .and_then(|book| book.execution_terms.get(&source.reservation_id));
    validate_native_terms(
        &source,
        current_certificate,
        original_native.fields(),
        order.u_px,
    )
    .map_err(invalid)?;
    let spec = config
        .specs
        .get(&c.symbol)
        .ok_or_else(|| invalid("T97 spec missing"))?;
    config.mmr.validate_spec(spec).map_err(invalid)?;
    if input.replan.qty > order.order.target()
        || spec
            .floor_qty(input.replan.qty, source.limit_px)
            .map_err(invalid)?
            != input.replan.qty
    {
        return Err(invalid(
            "T97 quantity exceeds native target or venue bounds",
        ));
    }
    let claim = compute_margin_claim(
        &IsolatedPosition {
            side: c.side,
            qty: input.replan.qty,
            cost: Money::notional(source.limit_px, input.replan.qty),
        },
        source.leverage,
        input.replan.emergency_px,
        c.ledger.fee_schedule(),
    )
    .map_err(invalid)?;
    let terms = CertifiedExecutionTerms {
        native_intent_hash: order.order.intent_hash(),
        certified_at: input.at,
        sweep_basis: input.sweep_basis,
        target_qty: input.replan.qty,
        emergency_px: input.replan.emergency_px,
        u_px: input.u_px,
        joint_qty: input.joint_position.qty,
        joint_cost: input.joint_position.cost,
        joint_emergency: input.joint_emergency,
        liquidation_buffer: input.liquidation_buffer,
        touch: false,
        margin: claim.margin,
        expected_fees: claim.expected_fees,
    };
    validate_execution(c, &source, &terms).map_err(invalid)?;
    validate_liquidation(c, &source, &terms, config)?;
    let current_claim = compute_margin_claim(
        &IsolatedPosition {
            side: c.side,
            qty: order.order.target(),
            cost: Money::notional(source.limit_px, order.order.target()),
        },
        source.leverage,
        order.order.emergency_px(),
        c.ledger.fee_schedule(),
    )
    .map_err(invalid)?;
    if terms.margin > current_claim.margin
        || terms.expected_fees > current_claim.expected_fees
        || Money::notional(terms.u_px, terms.target_qty)
            > Money::notional(order.u_px, order.order.target())
    {
        return Err(invalid("T97 increases current reserved capital or risk"));
    }
    Ok(terms)
}

/// Called only after ReplaceOnSweep succeeds; a refused/mark-through proposal is never stored.
pub fn record_sweep_terms(
    c: &mut CampaignState,
    original: &StageOrder,
    step: &LimitStep,
    terms: CertifiedExecutionTerms,
    config: &KernelConfig,
) -> Result<(), KernelError> {
    if !may_replan(c, original)
        || !matches!(step.action, LimitAction::ReplaceOnSweep { .. })
        || step.order.intent() != original.order.intent()
    {
        return Err(invalid(
            "T97 certificate has no successful native replacement",
        ));
    }
    let source = original
        .margin_source
        .ok_or_else(|| invalid("T97 source missing"))?;
    validate_sources(c).map_err(invalid)?;
    let before = original
        .order
        .capture_source(terms.certified_at)
        .map_err(invalid)?;
    let current_certificate = c
        .margin_sources
        .as_ref()
        .and_then(|book| book.execution_terms.get(&source.reservation_id));
    validate_native_terms(&source, current_certificate, before.fields(), original.u_px)
        .map_err(invalid)?;
    let native = step
        .order
        .capture_source(terms.certified_at)
        .map_err(invalid)?;
    validate_native_terms(&source, Some(&terms), native.fields(), terms.u_px).map_err(invalid)?;
    validate_execution(c, &source, &terms).map_err(invalid)?;
    validate_liquidation(c, &source, &terms, config)?;
    let book = c
        .margin_sources
        .as_mut()
        .ok_or_else(|| invalid("T97 source book missing"))?;
    if book
        .execution_terms
        .get(&source.reservation_id)
        .is_some_and(|old| {
            terms.certified_at <= old.certified_at || terms.target_qty > old.target_qty
        })
    {
        return Err(invalid("T97 certificate regressed or grew"));
    }
    book.execution_terms.insert(source.reservation_id, terms);
    refresh(c)
}

fn is_false(value: &bool) -> bool {
    !*value
}

/// The touch re-peg facts of [`certify_touch_resize`].
pub struct TouchCertification {
    /// `u(P)` at the new touch (the fills of the resized order book `R_filled` with it).
    pub u_px: Px,
    pub at: Ts,
    pub joint_position: IsolatedPosition,
    pub joint_emergency: Px,
    pub liquidation_buffer: Px,
}

/// D-57 ② (lead decision 2026-10-13): certifies a quantity-only replace of a never-filled
/// touch-pegged stage order at its original L* — same intent, same E, `q·u` and the margin claim
/// not above the current ones — and records it as the reservation's execution terms, so the
/// order's fills book `R_filled` at the new `u` and the projected margin follows the new
/// quantity. No new capital approval: the replace only lowers risk.
pub fn certify_touch_resize(
    c: &mut CampaignState,
    original: &StageOrder,
    resized: &crypto_shadow::limit_policy::WorkingOrder,
    input: TouchCertification,
    config: &KernelConfig,
) -> Result<(), KernelError> {
    let source = original
        .margin_source
        .ok_or_else(|| invalid("touch resize source missing"))?;
    // E-6 (2026-10-14 pre-shadow review): within the grant's quantity, up or down.
    if original.order.booked().0 != 0
        || resized.intent() != original.order.intent()
        || resized.emergency_px() != original.order.emergency_px()
        || resized.target() > source.target_qty
        || input.at < original.posted_at
        || input.joint_position.side != c.side
    {
        return Err(invalid(
            "touch resize needs the same unfilled order within its granted quantity",
        ));
    }
    validate_sources(c).map_err(invalid)?;
    let before = original.order.capture_source(input.at).map_err(invalid)?;
    let current_certificate = c
        .margin_sources
        .as_ref()
        .and_then(|book| book.execution_terms.get(&source.reservation_id))
        .copied();
    validate_native_terms(
        &source,
        current_certificate.as_ref(),
        before.fields(),
        original.u_px,
    )
    .map_err(invalid)?;
    let qty = resized.target();
    let claim = compute_margin_claim(
        &IsolatedPosition {
            side: c.side,
            qty,
            cost: Money::notional(source.limit_px, qty),
        },
        source.leverage,
        resized.emergency_px(),
        c.ledger.fee_schedule(),
    )
    .map_err(invalid)?;
    let terms = CertifiedExecutionTerms {
        native_intent_hash: original.order.intent_hash(),
        certified_at: input.at,
        sweep_basis: before.fields().sweep_basis,
        target_qty: qty,
        emergency_px: resized.emergency_px(),
        u_px: input.u_px,
        joint_qty: input.joint_position.qty,
        joint_cost: input.joint_position.cost,
        joint_emergency: input.joint_emergency,
        liquidation_buffer: input.liquidation_buffer,
        touch: true,
        margin: claim.margin,
        expected_fees: claim.expected_fees,
    };
    let native = resized.capture_source(input.at).map_err(invalid)?;
    validate_native_terms(&source, Some(&terms), native.fields(), terms.u_px).map_err(invalid)?;
    validate_execution(c, &source, &terms).map_err(invalid)?;
    validate_liquidation(c, &source, &terms, config)?;
    // `validate_execution` already bounds `q·u` by the approved grant `q_source·u_source`, and the
    // check above bounds `q` by the granted quantity: under E-6 a later certificate may grow back
    // toward the grant (2026-10-19 pre-build review), it only must not go back in time.
    if current_certificate.is_some_and(|old| terms.certified_at <= old.certified_at) {
        return Err(invalid("touch resize regresses its certificate"));
    }
    let book = c
        .margin_sources
        .as_mut()
        .ok_or_else(|| invalid("touch resize source book missing"))?;
    book.execution_terms.insert(source.reservation_id, terms);
    refresh(c)
}

pub fn validate_native_terms(
    source: &GrantedMarginSource,
    terms: Option<&CertifiedExecutionTerms>,
    native: &WorkingOrderSourceFields,
    u_px: Px,
) -> Result<(), MarginRefusal> {
    let valid = if let Some(terms) = terms {
        terms.native_intent_hash == native.intent.intent_hash
            && terms.certified_at >= native.intent.body.created_at
            && terms.certified_at <= native.captured_at
            && native
                .fills
                .first()
                .is_none_or(|fill| terms.certified_at <= fill.filled_at)
            && terms.sweep_basis == native.sweep_basis
            && terms.target_qty == native.target
            && terms.emergency_px == native.emergency_px
            && terms.u_px == u_px
    } else {
        source.target_qty == native.target
            && source.emergency_px == native.emergency_px
            && source.u_px == u_px
    };
    if !valid || native.intent.body.qty > source.target_qty {
        return Err(MarginRefusal::SourceMismatch);
    }
    Ok(())
}

fn validate_execution(
    c: &CampaignState,
    source: &GrantedMarginSource,
    terms: &CertifiedExecutionTerms,
) -> Result<(), MarginRefusal> {
    if terms.target_qty.0 <= 0
        || terms.target_qty > source.target_qty
        || terms.emergency_px.0 <= 0
        || terms.u_px.0 <= 0
        || terms.sweep_basis.0 <= 0
        || terms.joint_qty < terms.target_qty
        || terms.joint_cost < Money::notional(source.limit_px, terms.target_qty)
        || terms.joint_emergency.0 <= 0
        || terms.liquidation_buffer.0 < 0
        || (!terms.touch && c.opened_at.is_some_and(|at| at < terms.certified_at))
        || Money::notional(terms.u_px, terms.target_qty)
            > Money::notional(source.u_px, source.target_qty)
        || terms.margin.0 < 0
        || terms.expected_fees.0 < 0
        || terms.margin > source.margin
        || terms.expected_fees > source.expected_fees
    {
        return Err(MarginRefusal::SourceMismatch);
    }
    if match c.side {
        crypto_domain::symbol::Side::Long => terms.joint_emergency > terms.emergency_px,
        crypto_domain::symbol::Side::Short => terms.joint_emergency < terms.emergency_px,
    } {
        return Err(MarginRefusal::SourceMismatch);
    }
    let claim = compute_margin_claim(
        &IsolatedPosition {
            side: c.side,
            qty: terms.target_qty,
            cost: Money::notional(source.limit_px, terms.target_qty),
        },
        source.leverage,
        terms.emergency_px,
        c.ledger.fee_schedule(),
    )
    .map_err(|_| MarginRefusal::Arithmetic)?;
    if claim.margin != terms.margin || claim.expected_fees != terms.expected_fees {
        return Err(MarginRefusal::SourceMismatch);
    }
    Ok(())
}

pub(crate) fn validate_liquidation(
    c: &CampaignState,
    source: &GrantedMarginSource,
    terms: &CertifiedExecutionTerms,
    config: &KernelConfig,
) -> Result<(), KernelError> {
    let spec = config
        .specs
        .get(&c.symbol)
        .ok_or_else(|| invalid("T97 spec missing"))?;
    config.mmr.validate_spec(spec).map_err(invalid)?;
    let minimum_buffer = crypto_campaign::feasibility::compute_liq_buffer(
        &config.policies.risk,
        Px(0),
        c.geometry.a_f64,
    )
    .map_err(invalid)?;
    if terms.liquidation_buffer < minimum_buffer
        || spec
            .floor_qty(terms.target_qty, source.limit_px)
            .map_err(invalid)?
            != terms.target_qty
        || terms.joint_cost > config.mmr.max_notional
        || !liq_feasible(
            &IsolatedPosition {
                side: c.side,
                qty: terms.joint_qty,
                cost: terms.joint_cost,
            },
            source.leverage,
            &MaintenanceTerms::from(spec),
            terms.joint_emergency,
            terms.liquidation_buffer,
        )
        .map_err(invalid)?
    {
        return Err(invalid(
            "T97 original L* is not jointly liquidation feasible",
        ));
    }
    Ok(())
}

fn invalid(detail: impl std::fmt::Display) -> KernelError {
    KernelError::Campaign(format!("margin commitment: {detail}"))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MarginRefusal {
    SourceMissing,
    SourceBudget,
    SourceMismatch,
    LayerGrantConflict,
    Arithmetic,
}

impl std::fmt::Display for MarginRefusal {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str(self.code())
    }
}

impl MarginRefusal {
    pub fn code(self) -> &'static str {
        match self {
            Self::SourceMissing => "CAPITAL_MARGIN_SOURCE_MISSING",
            Self::SourceBudget => "CAPITAL_MARGIN_SOURCE_BUDGET",
            Self::SourceMismatch => "CAPITAL_MARGIN_SOURCE_MISMATCH",
            Self::LayerGrantConflict => "CAPITAL_MARGIN_LAYER_GRANT_CONFLICT",
            Self::Arithmetic => "CAPITAL_MARGIN_ARITHMETIC",
        }
    }
}

struct Settlement {
    layer_id: LayerId,
    kind: LayerKind,
    filled_qty: Qty,
    filled_risk: Money,
    open: bool,
}

fn settlement(
    c: &CampaignState,
    source: &GrantedMarginSource,
) -> Result<Settlement, MarginRefusal> {
    let Some((intent, target)) = c.budget.reservation_source(source.reservation_id) else {
        return Err(MarginRefusal::SourceMissing);
    };
    if intent != source.approval_intent_hash || target != source.target_qty {
        return Err(MarginRefusal::SourceMismatch);
    }
    let (reservation, qty, risk, open) =
        if let Some(ended) = c.budget.read_released_source(source.reservation_id) {
            (
                ended.first_release.reservation,
                ended.filled_qty,
                ended.filled_risk,
                false,
            )
        } else {
            let reservation = c
                .budget
                .open_reservations()
                .find(|r| r.reservation_id == source.reservation_id)
                .ok_or(MarginRefusal::SourceMissing)?;
            (
                *reservation,
                reservation.filled_qty,
                reservation.filled_risk,
                true,
            )
        };
    let current = c
        .margin_sources
        .as_ref()
        .ok_or(MarginRefusal::SourceMissing)?
        .current_terms(source);
    if reservation.layer_id != source.layer_id
        || reservation.kind != source.kind
        || qty.0 < 0
        || qty > current.target_qty
        || risk != Money::notional(current.u_px, qty)
    {
        return Err(MarginRefusal::SourceMismatch);
    }
    Ok(Settlement {
        layer_id: reservation.layer_id,
        kind: reservation.kind,
        filled_qty: qty,
        filled_risk: risk,
        open,
    })
}

/// Authenticate the current derived book against original grants, without choosing a new L*.
pub fn validate_sources(c: &CampaignState) -> Result<(), MarginRefusal> {
    let book = c
        .margin_sources
        .as_ref()
        .ok_or(MarginRefusal::SourceMissing)?;
    if book.source_limit == 0
        || book.sources.len() > book.source_limit
        || book.execution_terms.len() > book.sources.len()
        || book
            .execution_terms
            .keys()
            .any(|id| !book.sources.contains_key(id))
    {
        return Err(MarginRefusal::SourceBudget);
    }
    for (id, source) in &book.sources {
        if *id != source.reservation_id
            || source.target_qty.0 <= 0
            || source.limit_px.0 <= 0
            || source.emergency_px.0 <= 0
            || source.u_px.0 <= 0
            || source.leverage == 0
            || source.leverage > c.mgmt.leverage
            || source.margin.0 < 0
            || source.expected_fees.0 < 0
        {
            return Err(MarginRefusal::SourceMismatch);
        }
        let settled = settlement(c, source)?;
        if settled.filled_qty.0 > 0 && c.ledger.layer(source.layer_id).is_none() {
            return Err(MarginRefusal::SourceMissing);
        }
        let position = IsolatedPosition {
            side: c.side,
            qty: source.target_qty,
            cost: Money::notional(source.limit_px, source.target_qty),
        };
        let original = compute_margin_claim(
            &position,
            source.leverage,
            source.emergency_px,
            c.ledger.fee_schedule(),
        )
        .map_err(|_| MarginRefusal::Arithmetic)?;
        if original != source.claim() {
            return Err(MarginRefusal::SourceMismatch);
        }
        if let Some(terms) = book.execution_terms.get(id) {
            validate_execution(c, source, terms)?;
        }
    }
    if c.budget
        .open_reservations()
        .any(|r| !book.sources.contains_key(&r.reservation_id))
    {
        return Err(MarginRefusal::SourceMissing);
    }
    Ok(())
}

/// The native ledger's layer quantities and cost bases are the only surviving exposure owner.
/// The existing native contract has one filled grant per layer. Ambiguous mixed grants refuse
/// new risk; they are never assigned an average or highest leverage by this projection.
pub fn project(c: &CampaignState) -> Result<Vec<MarginClaim>, MarginRefusal> {
    validate_sources(c)?;
    let book = c
        .margin_sources
        .as_ref()
        .ok_or(MarginRefusal::SourceMissing)?;
    let mut claims = Vec::new();
    for layer in c.ledger.layer_books() {
        let mut owner = None;
        for source in book
            .sources
            .values()
            .filter(|s| s.layer_id == layer.layer_id)
        {
            let settled = settlement(c, source)?;
            if settled.filled_qty.0 > 0 {
                if owner.is_some() {
                    return Err(MarginRefusal::LayerGrantConflict);
                }
                owner = Some((source, settled));
            }
        }
        let (source, settled) = owner.ok_or(MarginRefusal::SourceMissing)?;
        if settled.layer_id != layer.layer_id
            || settled.kind != layer.kind
            || settled.filled_qty != layer.filled_qty
            || settled.filled_risk != layer.filled_risk
            || book.current_terms(source).u_px != layer.u_px
            || layer.open_qty > layer.filled_qty
        {
            return Err(MarginRefusal::SourceMismatch);
        }
        if layer.open_qty.0 > 0 {
            let position = IsolatedPosition {
                side: c.side,
                qty: layer.open_qty,
                cost: layer.open_basis,
            };
            let emergency = c
                .protection
                .map_or(book.current_terms(source).emergency_px, |p| {
                    p.realtime_stop.px
                });
            claims.push(
                compute_margin_claim(
                    &position,
                    source.leverage,
                    emergency,
                    c.ledger.fee_schedule(),
                )
                .map_err(|_| MarginRefusal::Arithmetic)?,
            );
        }
    }
    for source in book.sources.values() {
        let settled = settlement(c, source)?;
        if !settled.open {
            continue;
        }
        let current = book.current_terms(source);
        let qty = current
            .target_qty
            .checked_sub(settled.filled_qty)
            .map_err(|_| MarginRefusal::Arithmetic)?;
        if qty.0 > 0 {
            let position = IsolatedPosition {
                side: c.side,
                qty,
                cost: Money::notional(source.limit_px, qty),
            };
            claims.push(
                compute_margin_claim(
                    &position,
                    source.leverage,
                    current.emergency_px,
                    c.ledger.fee_schedule(),
                )
                .map_err(|_| MarginRefusal::Arithmetic)?,
            );
        }
    }
    Ok(claims)
}

/// Exact owners release only ended, unfilled quantity. Legacy/ambiguous owners retain their
/// previous book and a native unlevered exposure upper bound, while approval reports refusal.
pub fn refresh(c: &mut CampaignState) -> Result<(), KernelError> {
    if let Ok(claims) = project(c) {
        c.claims = claims;
        return Ok(());
    }
    let Some(protection) = c.protection else {
        return Ok(());
    };
    let Some(bound) = c
        .ledger
        .calculate_margin_claim(1, protection.realtime_stop.px)
        .map_err(invalid)?
    else {
        return Ok(());
    };
    let held = c
        .claims
        .iter()
        .try_fold(Money(0), |n, claim| n.checked_add(claim.total()?))
        .map_err(invalid)?;
    let required = bound.total().map_err(invalid)?;
    if required > held {
        // This adds only missing conservative debt. No historical claim or receipt is erased.
        c.claims.push(MarginClaim {
            margin: required.checked_sub(held).map_err(invalid)?,
            expected_fees: Money(0),
        });
    }
    Ok(())
}

pub fn refusal(c: &CampaignState) -> Option<MarginRefusal> {
    project(c).err()
}
