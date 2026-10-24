//! Card pricing inputs and re-pricing (SC-CORE `slip` · `fund_rate` · ε · 「창·결손에서의 진입」
//! cost rows). Shared by creation, TOUCH binding and view revisions.
use crypto_domain::ids::{CardId, LevelTrackId};
use crypto_domain::level::EpisodeGeom;
use crypto_domain::num::{Px, Rate, Ts};
use crypto_domain::scenario::{
    EntryStage, RevisionCause, ScenarioCardFields, ScenarioLifecycle, ScenarioRevisionKind,
};
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_map::lsm::geometry::compute_zone_eps;
use crypto_map::policy::LsmPolicy;
use crypto_map::views::ViewEntry;

use super::input::{CostInput, CostInputMismatch, StfStep, SymbolStep};
use super::{BookError, ScenarioBook, StepContext, input_error};
use crate::bundle::stages::PackageStageRequest;
use crate::cards::policy::ScenarioPolicy;
use crate::cards::{
    build_stage_plan, compute_build_zone, is_build_zone_short_of_target, plan_stages,
};
use crate::risk_geometry::{
    CostTerms, GateThresholds, SlipInputs, estimate_fund_rate, estimate_slip,
};
use crate::room_gate::{AnchorGeometry, CardGateInput, CardGateOutcome, evaluate_card_gate};

/// Cost terms of one card side.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) struct Pricing {
    pub terms: CostTerms,
}

/// Capability / cost-input disagreements of a symbol (tags.rs module doc).
pub(super) fn evaluate_cost_input_mismatches(
    symbol: &SymbolStep<'_>,
    at: Ts,
) -> Vec<CostInputMismatch> {
    let (caps, costs) = (&symbol.capabilities, symbol.costs);
    let pairs = [
        (
            CostInput::Spread,
            caps.is_book_ready(),
            costs.spread_p95.is_some(),
        ),
        (
            CostInput::Atr1m,
            caps.is_bar_ready(Tf::M1),
            costs.atr_1m.is_some(),
        ),
        (
            CostInput::Atr5m,
            caps.is_bar_ready(Tf::M5),
            costs.atr_5m.is_some(),
        ),
        (
            CostInput::Funding,
            caps.is_funding_ready(),
            costs.funding_per_interval.is_some(),
        ),
    ];
    pairs
        .into_iter()
        .filter(|(_, ready, present)| ready != present)
        .map(
            |(input, capability_ready, input_present)| CostInputMismatch {
                at,
                symbol: symbol.symbol,
                input,
                capability_ready,
                input_present,
            },
        )
        .collect()
}

/// `slip` and `fund_rate` from the inputs the capability mask admits (tags.rs module doc);
/// `None` when no slip can be formed (no 1m and no 5m ATR).
pub(super) fn compute_pricing(
    symbol: &SymbolStep<'_>,
    side: Side,
    stf: Tf,
    policy: &ScenarioPolicy,
) -> Result<Option<Pricing>, BookError> {
    let caps = &symbol.capabilities;
    let costs = symbol.costs;
    let inputs = SlipInputs {
        spread_p95: costs.spread_p95.filter(|_| caps.is_book_ready()),
        atr_1m: costs.atr_1m.filter(|_| caps.is_bar_ready(Tf::M1)),
        atr_5m: costs.atr_5m.filter(|_| caps.is_bar_ready(Tf::M5)),
    };
    let Some(slip) = estimate_slip(inputs, policy.slip)? else {
        return Ok(None);
    };
    let interval = stf
        .fixed_interval()
        .ok_or(input_error("sTF has a fixed interval"))?;
    let bars = policy
        .expected_hold_bars
        .read(stf)
        .ok_or(input_error("sTF is 15m, 1H or 4H"))?;
    let hold = interval.checked_mul(i64::from(bars))?;
    let funding = costs
        .funding_per_interval
        .filter(|_| caps.is_funding_ready());
    let fund = estimate_fund_rate(
        side,
        funding,
        hold,
        policy.funding_fallback,
        policy.funding_interval,
    )?;
    Ok(Some(Pricing {
        terms: CostTerms {
            fees: policy.fees,
            slip: slip.slip,
            fund_rate: fund.fund_rate,
        },
    }))
}

/// The sTF view's geometry before a TOUCH: ε = max(tick, `lsm.eps_k`·A_s + c·uncertainty) (OBS-04
/// 척도; c = `lsm.eps_uncertainty_c`, 0 by default — ablation ⑯), the same ε the LSM freezes.
pub(super) fn view_anchor(
    entry: &ViewEntry,
    tick: Px,
    lsm: &LsmPolicy,
) -> Result<AnchorGeometry, BookError> {
    let a = entry.view.a_s_f64;
    Ok(AnchorGeometry {
        lo: entry.view.lo,
        hi: entry.view.hi,
        eps: compute_zone_eps(a, tick, (entry.view.lo, entry.view.hi), lsm)?,
        a,
    })
}

/// The episode geometry frozen at TOUCH (I3).
pub(super) fn frozen_anchor(geom: &EpisodeGeom) -> AnchorGeometry {
    AnchorGeometry {
        lo: geom.lo,
        hi: geom.hi,
        eps: geom.eps,
        a: geom.a_f64,
    }
}

/// `sweep_low_since_TOUCH` (long) / `sweep_high_since_TOUCH` (short) of a track.
pub(super) fn read_sweep(stf: &StfStep<'_>, track: LevelTrackId, side: Side) -> Option<Px> {
    let sweep = stf.sweeps.iter().find(|sweep| sweep.track_id == track)?;
    Some(match side {
        Side::Long => sweep.low,
        Side::Short => sweep.high,
    })
}

/// Geometry of a re-pricing.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(super) struct Reprice {
    pub anchor: AnchorGeometry,
    /// `T1_near` (tick-aligned by the gate).
    pub t1_near: Px,
    pub sweep: Option<Px>,
    pub terms: CostTerms,
    pub tick: Px,
}

impl ScenarioBook {
    /// The gate of a book card under new geometry.
    pub(super) fn evaluate_reprice(
        &self,
        ctx: &StepContext<'_, '_>,
        card_id: CardId,
        reprice: &Reprice,
    ) -> Result<CardGateOutcome, BookError> {
        let entry = self
            .cards
            .get(&card_id)
            .ok_or(input_error("re-priced card is in the book"))?;
        let input = CardGateInput {
            side: entry.card.side,
            anchor: reprice.anchor,
            t1_near: reprice.t1_near,
            sweep: reprice.sweep,
            terms: reprice.terms,
            thresholds: read_package_thresholds(ctx, &entry.card)?,
            peg_cap_k: ctx.policy.peg_cap_k,
            emergency_m: ctx.policy.emergency_m,
            tick: reprice.tick,
        };
        Ok(evaluate_card_gate(&input)?)
    }

    /// REVISED with the re-priced lines, `net_room_r`, stages and the caller's `change`
    /// (binding never invalidates; the view revision decides invalidation itself).
    pub(super) fn reprice_card(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        card_id: CardId,
        reprice: &Reprice,
        cause: RevisionCause,
        change: impl FnOnce(&mut ScenarioCardFields),
    ) -> Result<(), BookError> {
        let outcome = self.evaluate_reprice(ctx, card_id, reprice)?;
        let gate = *outcome.gate();
        let entry = self
            .cards
            .get(&card_id)
            .ok_or(input_error("re-priced card is in the book"))?;
        let side = entry.card.side;
        let scout = entry.card.stages.contains(&EntryStage::Scout);
        let zone = compute_build_zone(side, &reprice.anchor, ctx.policy.build_zone_k)?;
        let common_stages = plan_stages(
            scout,
            is_build_zone_short_of_target(side, zone, gate.t1_near),
        );
        let plan = if let Some(pin) = &entry.card.pin.package {
            ctx.input.packages.read_stage_plan(
                pin,
                &PackageStageRequest {
                    recipes: &entry.card.pin.recipe_versions,
                    side,
                    anchor: &reprice.anchor,
                    scout_allowed: scout,
                    t1_near: gate.t1_near,
                    reference_px: gate.reference_px,
                    common: ctx.policy,
                },
            )?
        } else {
            build_stage_plan(
                &common_stages,
                side,
                &reprice.anchor,
                gate.reference_px,
                ctx.policy,
            )?
        };
        if plan.is_empty() {
            return self.record_revision(
                ctx,
                card_id,
                ScenarioRevisionKind::Invalidated,
                cause,
                |f| {
                    f.lifecycle = ScenarioLifecycle::Invalidated;
                },
            );
        }
        let stages = plan.iter().map(|entry| entry.stage).collect();
        let kind = ScenarioRevisionKind::Revised;
        self.record_revision(ctx, card_id, kind, cause, |f| {
            change(f);
            f.anchor_zone.lo = reprice.anchor.lo;
            f.anchor_zone.hi = reprice.anchor.hi;
            f.thesis_px = gate.thesis_px;
            f.emergency_px = gate.emergency_px;
            f.pin.emergency_px = gate.emergency_px;
            f.targets.t1_near = gate.t1_near;
            f.net_room_r = gate.reading.net_room_r.unwrap_or_default();
            f.stages = stages;
        })?;
        if let Some(entry) = self.cards.get_mut(&card_id) {
            entry.anchor = reprice.anchor;
            entry.gate = gate;
            entry.stage_plan = plan;
        }
        Ok(())
    }
}

/// The card's package T1 rule (D-51); a card without a package keeps the nearest blocking view.
pub(super) fn read_package_target(
    ctx: &StepContext<'_, '_>,
    card: &crypto_domain::scenario::ScenarioCard,
) -> Result<crypto_map::targets::TargetRule, BookError> {
    match &card.pin.package {
        Some(pin) => Ok(ctx.input.packages.read_limits(pin)?.target),
        None => Ok(crypto_map::targets::TargetRule::NextBlocking),
    }
}

/// A package may tighten, never relax, the common room threshold on any repricing; the floor
/// joins the alignment row by `ScenarioPolicy::package_gate_thresholds` (D-60 ② · D-88), the
/// rule of the card's creation and of the kernel's intent and stage re-gates.
pub(super) fn read_package_thresholds(
    ctx: &StepContext<'_, '_>,
    card: &crypto_domain::scenario::ScenarioCard,
) -> Result<GateThresholds, BookError> {
    let floor = match &card.pin.package {
        Some(pin) => Some(read_package_room_floor(
            &ctx.input.packages.read_limits(pin)?,
        )?),
        None => None,
    };
    Ok(ctx.policy.package_gate_thresholds(card.alignment, floor))
}

/// The package's `min_room_r` as a [`Rate`].
pub(super) fn read_package_room_floor(
    limits: &crate::bundle::source::ScenarioLimits,
) -> Result<Rate, BookError> {
    i64::try_from(limits.min_room_r.e8)
        .map(Rate)
        .map_err(|_| input_error("package room floor fits the numeric rate contract"))
}
