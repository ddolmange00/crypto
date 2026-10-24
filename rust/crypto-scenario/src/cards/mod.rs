//! Card assembly: gate, stages, targets and the target plan (STRATEGY §5 SC-CORE 생성 조건 ② ③
//! ④ · 카드 필드 · 「진입 단계 × 카드」 · SC-SB/SX/RB/RF 정렬별 rows; PLAN I26 C50-01 · C50-03,
//! T08c · T37c). Pure; the book gathers the inputs (`book::create`).
//!
//! - Stages (`entry_stages[]`): SCOUT only for PRIMARY cards or the T69 BTC exception, and only
//!   while 15m/5m can produce SCOUT triggers ("15m/5m GAPPED → CONFIRMATION부터"); CONFIRMATION
//!   always; CONVICTION when its pre-registered build zone exists (below).
//! - Target plan (T37c): AGAINST = T1 in full resting, runner 0, size ×0.5, no PROMOTE, no PYRAMID;
//!   NEUTRAL = 60/40, ×0.7, PYRAMID after PROMOTE only; WITH = 40/60, ×1.0, PYRAMID eligible
//!   (size also × `risk.rank_mult`).
//!
//! Decisions (canon silent):
//! - **T08c: a stage exists only on a real structural anchor.** Every stage is priced from the
//!   anchor view, never interpolated between the entry and I: SCOUT / CONFIRMATION peg to the
//!   anchor edge (cap `edge ± exec.peg_cap·A_s`), CONVICTION to the build zone `[hi, hi +
//!   card.build_zone·A_s]` (long) that the anchor edge opens. A build zone that reaches `T1_near`
//!   has no room of its own between the anchor and the target, so CONVICTION is not planned (no
//!   stand-in price). CONVICTION's own anchor (a new sTF HL > I) is the trigger layer's
//!   qualification at posting time.
//! - The T69 exception is evaluated at creation (`crypto_map::alignment::is_btc_scout_exception`);
//!   the trigger layer may re-evaluate it when a later BTC HELD arrives.
pub mod policy;

use std::collections::BTreeSet;

use crypto_domain::error::ContractError;
use crypto_domain::ids::{CardId, Digest32, EpisodeId, LevelTrackId, RecipeVersion, Revision};
use crypto_domain::ids::{TouchId, ViewId};
use crypto_domain::level::{AnchorLine, EpisodeGeom, StructuralRole};
use crypto_domain::num::{NumError, Px, Rate, Ts};
use crypto_domain::scenario::{
    AnchorStrength, CardKind, CardPin, CardTag, CardVariant, EntryStage, EvidenceItem,
    FirstTargetRef, ScenarioCard, ScenarioCardFields, ScenarioLifecycle, Targets, ZoneBand,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, MapBiasSource, Rank};
use crypto_map::targets::{FirstTarget, TargetGeometry};

pub use policy::{MAX_SCOUT_LEGS, RoomFloorMode, ScenarioPolicy, ScoutLadder};

use crate::risk_geometry::{CostTerms, RoomVerdict, compute_a_buffer};
use crate::room_gate::evaluate_card_gate;
use crate::room_gate::{AnchorGeometry, CardGate, CardGateInput, CardGateOutcome};
use crate::ttl::{TtlError, read_ttl_bars};

/// Why a card could not be assembled (input or arithmetic, never a trading rejection).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum CardError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Ttl(#[from] TtlError),
}

/// CONVICTION build zone: long `[hi, hi + k·A]`, short `[lo − k·A, lo]` (`card.build_zone`).
pub fn compute_build_zone(
    side: Side,
    anchor: &AnchorGeometry,
    build_zone_k: Rate,
) -> Result<ZoneBand, NumError> {
    let width = compute_a_buffer(build_zone_k, anchor.a)?;
    Ok(match side {
        Side::Long => ZoneBand {
            lo: anchor.hi,
            hi: anchor.hi.checked_add(width)?,
        },
        Side::Short => ZoneBand {
            lo: anchor.lo.checked_sub(width)?,
            hi: anchor.lo,
        },
    })
}

/// The build zone stops short of `T1_near` (module decision T08c).
pub fn is_build_zone_short_of_target(side: Side, zone: ZoneBand, t1_near: Px) -> bool {
    match side {
        Side::Long => zone.hi < t1_near,
        Side::Short => zone.lo > t1_near,
    }
}

/// `entry_stages[]` (module doc).
pub fn plan_stages(scout: bool, conviction: bool) -> Vec<EntryStage> {
    let mut stages = Vec::with_capacity(3);
    if scout {
        stages.push(EntryStage::Scout);
    }
    stages.push(EntryStage::Confirmation);
    if conviction {
        stages.push(EntryStage::Conviction);
    }
    stages
}

/// SCOUT allowed: PRIMARY or the T69 exception, and SCOUT triggers available.
pub fn is_scout_planned(rank: Rank, btc_exception: bool, scout_triggers: bool) -> bool {
    (rank == Rank::Primary || btc_exception) && scout_triggers
}

/// The structural price reference of a planned stage.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum StageAnchor {
    /// Peg toward the anchor edge, capped at `cap` (and at p*, `CardGate::order_limit`).
    EntryBand { cap: Px },
    /// Pre-registered CONVICTION build zone.
    BuildZone { band: ZoneBand },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StagePlanEntry {
    pub stage: EntryStage,
    pub anchor: StageAnchor,
}

/// Structural references of `stages` (read-only view for the trigger layer).
pub fn build_stage_plan(
    stages: &[EntryStage],
    side: Side,
    anchor: &AnchorGeometry,
    cap: Px,
    policy: &ScenarioPolicy,
) -> Result<Vec<StagePlanEntry>, NumError> {
    let zone = compute_build_zone(side, anchor, policy.build_zone_k)?;
    Ok(stages
        .iter()
        .map(|&stage| StagePlanEntry {
            stage,
            anchor: match stage {
                EntryStage::Scout | EntryStage::Confirmation => StageAnchor::EntryBand { cap },
                EntryStage::Conviction => StageAnchor::BuildZone { band: zone },
            },
        })
        .collect())
}

/// PYRAMID eligibility by alignment (SC-SB/RB 정렬별).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum PyramidEligibility {
    Eligible,
    AfterPromote,
    Never,
}

/// T1 / runner split and size multiplier of a card (T37c).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TargetPlan {
    /// Share taken at T1 (TACTICAL; AGAINST = 1.0, "T1 전량 resting").
    pub t1_fraction: Rate,
    pub runner_fraction: Rate,
    /// `m_align × m_rank` (floored product).
    pub size_mult: Rate,
    pub promote_allowed: bool,
    pub pyramid: PyramidEligibility,
}

/// SC-SB/SX/RB/RF 정렬별 rows (T37c).
pub fn build_target_plan(
    alignment: Alignment,
    rank: Rank,
    policy: &ScenarioPolicy,
) -> Result<TargetPlan, NumError> {
    let unit = crypto_domain::num::E8;
    let runner = policy.runner_fraction.read(alignment);
    let m_align = i128::from(policy.alignment_mult.read(alignment).0);
    let m_rank = i128::from(policy.rank_mult(rank).0);
    let size = (m_align * m_rank).div_euclid(i128::from(unit));
    Ok(TargetPlan {
        t1_fraction: Rate(unit.checked_sub(runner.0).ok_or(NumError::Overflow {
            op: "1 − runner_fraction",
        })?),
        runner_fraction: runner,
        size_mult: Rate(i64::try_from(size).map_err(|_| NumError::Overflow {
            op: "m_align × m_rank",
        })?),
        promote_allowed: alignment != Alignment::Against,
        pyramid: match alignment {
            Alignment::With => PyramidEligibility::Eligible,
            Alignment::Neutral => PyramidEligibility::AfterPromote,
            Alignment::Against => PyramidEligibility::Never,
        },
    })
}

/// Everything a card needs; the book computes it (`book::create`).
#[derive(Debug, Clone)]
pub struct CardSeed<'a> {
    pub card_id: CardId,
    pub symbol: Symbol,
    pub stf: Tf,
    pub view_id: ViewId,
    pub track_id: LevelTrackId,
    pub episode_id: EpisodeId,
    /// TOUCH binding and the frozen episode geometry.
    pub touch: Option<(TouchId, EpisodeGeom)>,
    pub structural_role: StructuralRole,
    pub kind: CardKind,
    pub variant: CardVariant,
    pub alignment: Alignment,
    pub map_bias_source: MapBiasSource,
    pub rank: Rank,
    pub anchor: AnchorGeometry,
    /// D-66 anchor-view strength facts at creation (`card.anchor_strength`).
    pub anchor_strength: Option<AnchorStrength>,
    /// D-70 indicator line of the anchor view (`None` = structure zone).
    pub anchor_line: Option<AnchorLine>,
    pub targets: &'a TargetGeometry,
    pub sweep: Option<Px>,
    pub terms: CostTerms,
    pub tick: Px,
    /// SCOUT allowed ([`is_scout_planned`]).
    pub scout: bool,
    pub tags: BTreeSet<CardTag>,
    /// Evidence lists (`book::evidence`); recorded only (I14).
    pub supporting_evidence: Vec<EvidenceItem>,
    pub conflicting_evidence: Vec<EvidenceItem>,
    pub map_revision: Revision,
    pub config_hash: Digest32,
    pub recipes: Vec<RecipeVersion>,
    pub package: Option<Box<crypto_domain::strategy_activation::PackagePin>>,
    pub created_at: Ts,
}

/// Gate failures that leave no card (funnel why-not).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum GateRejection {
    RoomFail,
    CostFail,
    IncompleteProfile,
}

#[derive(Debug, Clone)]
pub enum CardBuild {
    Created {
        card: Box<ScenarioCard>,
        gate: CardGate,
    },
    Rejected {
        reason: GateRejection,
        gate: CardGate,
    },
}

/// The map's T1/T2 as the card's `targets` with the tick-aligned `T1_near`.
pub fn build_card_targets(targets: &TargetGeometry, t1_near: Px) -> Targets {
    let t1 = match targets.t1 {
        FirstTarget::View { view_id, .. } => FirstTargetRef::View { view_id },
        FirstTarget::Provisional(origin) => FirstTargetRef::ApproachOrigin {
            band: ZoneBand {
                lo: origin.lo,
                hi: origin.hi,
            },
        },
    };
    Targets {
        t1,
        t1_near,
        t2: targets.t2,
    }
}

/// Gate inputs of a seed.
pub fn build_gate_input(seed: &CardSeed<'_>, policy: &ScenarioPolicy) -> CardGateInput {
    CardGateInput {
        side: seed.kind.side(),
        anchor: seed.anchor,
        t1_near: seed.targets.t1_near,
        sweep: seed.sweep,
        terms: seed.terms,
        thresholds: policy.gate_thresholds(seed.alignment),
        peg_cap_k: policy.peg_cap_k,
        emergency_m: policy.emergency_m,
        tick: seed.tick,
    }
}

/// SC-CORE ② ③ ④ and the card fields; `Rejected` = no card (funnel).
pub fn build_card(seed: &CardSeed<'_>, policy: &ScenarioPolicy) -> Result<CardBuild, CardError> {
    let outcome = evaluate_card_gate(&build_gate_input(seed, policy))?;
    let gate = match outcome {
        CardGateOutcome::Pass(gate) => gate,
        CardGateOutcome::IncompleteProfile(gate) => {
            let reason = GateRejection::IncompleteProfile;
            return Ok(CardBuild::Rejected { reason, gate });
        }
        CardGateOutcome::Fail(gate) => {
            let reason = match gate.reading.verdict {
                RoomVerdict::CostFail => GateRejection::CostFail,
                RoomVerdict::Pass | RoomVerdict::RoomFail => GateRejection::RoomFail,
            };
            return Ok(CardBuild::Rejected { reason, gate });
        }
    };
    let side = seed.kind.side();
    let zone = compute_build_zone(side, &seed.anchor, policy.build_zone_k)?;
    let conviction = is_build_zone_short_of_target(side, zone, gate.t1_near);
    let fields = ScenarioCardFields {
        card_id: seed.card_id,
        revision: Revision(1),
        symbol: seed.symbol,
        scenario_tf: seed.stf,
        view_id: seed.view_id,
        track_id: seed.track_id,
        episode_id: seed.episode_id,
        touch_id: seed.touch.map(|(touch, _)| touch),
        structural_role: seed.structural_role,
        side,
        kind: seed.kind,
        variant: seed.variant,
        lifecycle: ScenarioLifecycle::Armed,
        alignment: seed.alignment,
        map_bias_source: seed.map_bias_source,
        rank: seed.rank,
        approach_character: None,
        evidence_score_f64: 0.0,
        calibrated_probability: None,
        anchor_zone: ZoneBand {
            lo: seed.anchor.lo,
            hi: seed.anchor.hi,
        },
        pinned_geometry: seed.touch.map(|(_, geom)| geom),
        anchor_strength: seed.anchor_strength,
        anchor_line: seed.anchor_line,
        stages: plan_stages(seed.scout, conviction),
        thesis_px: gate.thesis_px,
        emergency_px: gate.emergency_px,
        targets: build_card_targets(seed.targets, gate.t1_near),
        net_room_r: gate.reading.net_room_r.unwrap_or_default(),
        allowed_recipes: seed.recipes.iter().map(|v| v.recipe_id.clone()).collect(),
        supporting_evidence: seed.supporting_evidence.clone(),
        conflicting_evidence: seed.conflicting_evidence.clone(),
        tags: seed.tags.clone(),
        ttl_bars: read_ttl_bars(seed.stf, policy)?,
        pin: CardPin {
            package: seed.package.clone(),
            map_revision: seed.map_revision,
            recipe_versions: seed.recipes.clone(),
            config_hash: seed.config_hash,
            emergency_px: gate.emergency_px,
            calibration_artifact_id: None,
        },
        created_at: seed.created_at,
        revised_at: seed.created_at,
    };
    let card = Box::new(ScenarioCard::try_from(fields)?);
    Ok(CardBuild::Created { card, gate })
}
