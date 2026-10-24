//! Fixture decision tape of the ablation check (`super` module docs): the campaign / scenario
//! decisions an arm key feeds that run without a replay or a fill — PYRAMID eligibility (④), card
//! stage budgets (③), card target plans (⑤ ⑬), the card gate on a far and a near target (② ⑩),
//! the STATE-03 row-2 rank under a RANGE map (⑱) and `manage_decide` on R7 · T1_NEAR_REJECT ·
//! REJECT · APPROACH fixtures (④ ⑦ ⑫ ⑮ ⑰) — chained into one `DecisionChain` head (fixed RunKey,
//! so only the decisions differ). It is the decision evidence of the fill-dependent arms before
//! the 80 % shadow (`PASS_FIXTURE + PENDING_REAL(80%)`). Pure.
use crypto_campaign::checkpoint::CheckpointDecision;
use crypto_campaign::checkpoint::fingerprint::FingerprintGrade;
use crypto_campaign::manage::{
    AccountingStatus, AdvanceFacts, ContinuationFacts, GateFacts, ManageInput, MarginFacts,
    PositionFacts, ProtectionFacts, StfBar, TargetFacts, ThesisFacts, manage_decide,
};
use crypto_campaign::ratchet::close_stop::CloseStopVerdict;
use crypto_campaign::reservation::{CampaignBudget, LegReservation, PyramidFacts, ReleaseReason};
use crypto_domain::authority::KillMode;
use crypto_domain::campaign::{BuildPhase, TEvent};
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::fingerprint::{DecisionChain, RunKey, transition_digest};
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::scenario::{CardKind, EntryStage, ZoneBand};
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::trend::{Alignment, Hazard, Health, MapBias, MapBiasSource, Maturity, Rank};
use crypto_scenario::cards::build_target_plan;
use crypto_scenario::rank::{RankInput, evaluate_rank_with};
use crypto_scenario::risk_geometry::CostTerms;
use crypto_scenario::room_gate::{AnchorGeometry, CardGateInput, evaluate_card_gate};

use crate::config::ablation::ArmPolicySet;

pub type FixtureResult<T> = Result<T, Box<dyn std::error::Error>>;

const CAMPAIGN: CampaignId = CampaignId(1);

fn px(units: i64) -> Px {
    Px(units * E8)
}

fn cents(units: i64) -> Px {
    Px(units * 1_000_000)
}

const STAGES: [EntryStage; 3] = [
    EntryStage::Scout,
    EntryStage::Confirmation,
    EntryStage::Conviction,
];

/// BUILD stage budgets of a card planning every stage (③ `card.stage_split`), then PYRAMID
/// eligibility of the winner built from the first planned stage (④ `mgmt.max_adds`).
fn evaluate_budgets(set: &ArmPolicySet) -> FixtureResult<String> {
    let r0 = Money(100 * i128::from(E8) * i128::from(E8));
    let mut budget = CampaignBudget::open(CAMPAIGN, r0, &STAGES, set.reservation)?;
    let budgets = STAGES.map(|stage| budget.stage_budget(stage));
    let stage = STAGES
        .into_iter()
        .find(|stage| set.reservation.stage_share(*stage).0 > 0)
        .ok_or("a planned stage")?;
    let stage_budget = budget.stage_budget(stage)?.ok_or("planned stage budget")?;
    let qty = Qty(i64::try_from(stage_budget.0 / i128::from(E8))?);
    let request = CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LayerId(1),
        symbol: Symbol::BTC,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: set.reservation.stage_share(stage),
        limit_px: px(100),
        emergency_px: px(95),
        intent_hash: Digest32([1; 32]),
        requested_at: Ts(0),
    })?;
    let leg = LegReservation {
        reservation_id: ReservationId(1),
        layer_id: LayerId(1),
        qty,
        u_px: px(1),
        leg_cost: Money(0),
    };
    budget.reserve_stage(stage, &request, leg)?;
    budget.record_fill(ReservationId(1), qty, px(1))?;
    budget.release(ReservationId(1), ReleaseReason::Completed)?;
    let facts = PyramidFacts {
        alignment: Alignment::With,
        promoted: false,
        r_e_pnl: r0,
        maturity: Maturity::Mid,
        target_provisional: false,
        room_passes: true,
        in_event_window: false,
        protection: ProtectionStatus::Protected,
        authority: KillMode::Clear,
        htf_reversal_latch: false,
        continuation: Digest32([2; 32]),
    };
    let blocks = budget.evaluate_pyramid_eligibility(&facts);
    Ok(format!("{budgets:?} {blocks:?}"))
}

/// Card T1 / runner split per alignment and rank (⑤ ⑬ `mgmt.runner_fraction`).
fn evaluate_target_plans(set: &ArmPolicySet) -> FixtureResult<String> {
    let mut out = String::new();
    for alignment in [Alignment::With, Alignment::Neutral, Alignment::Against] {
        for rank in [Rank::Primary, Rank::Secondary] {
            out += &format!("{:?}", build_target_plan(alignment, rank, &set.scenario)?);
        }
    }
    Ok(out)
}

/// SC-CORE ③ · ④ card gate of a long SB with T1 at `t1_near` (⑩ `exec.peg_cap`; ② `card.room_gate`
/// on the near target).
fn evaluate_gate(set: &ArmPolicySet, t1_near: Px) -> FixtureResult<String> {
    let input = CardGateInput {
        side: Side::Long,
        anchor: AnchorGeometry {
            lo: px(100),
            hi: px(101),
            eps: cents(25),
            a: 1.0,
        },
        t1_near,
        sweep: None,
        terms: CostTerms {
            fees: set.scenario.fees,
            slip: cents(5),
            fund_rate: Rate(0),
        },
        thresholds: set.scenario.gate_thresholds(Alignment::With),
        peg_cap_k: set.scenario.peg_cap_k,
        emergency_m: set.scenario.emergency_m,
        tick: cents(1),
    };
    Ok(format!("{:?}", evaluate_card_gate(&input)?))
}

/// STATE-03 rank of an SB and an RF under a RANGE-sourced neutral map (row 2, ⑱
/// `rank.range_rejection` through `ScenarioPolicy::range_rejection_rank`).
fn evaluate_range_ranks(set: &ArmPolicySet) -> String {
    let input = RankInput {
        map_bias: MapBias::Neutral,
        map_bias_source: MapBiasSource::Range,
        health: Health::Healthy,
        maturity: Maturity::Mid,
        near_major: false,
        hazard: Hazard::Low,
        tf_conflict: false,
    };
    let rank = |kind| evaluate_rank_with(input, kind, set.scenario.range_rejection_rank);
    format!("{:?} {:?}", rank(CardKind::SB), rank(CardKind::RF))
}

/// A held long, T1 = [110, 112], S_close 99, nothing firing.
fn build_manage_input(event: TEvent, alignment: Alignment, set: &ArmPolicySet) -> ManageInput {
    ManageInput {
        permissions: crypto_scenario::bundle::management::ManagementPermissions::COMMON,
        campaign_id: CAMPAIGN,
        side: Side::Long,
        decided_at: Ts(10_000),
        position: PositionFacts {
            build: BuildPhase::Built,
            inventory: Qty(E8),
            avg_px: px(100),
            tick: cents(1),
            step: Qty(100_000),
            resting_increase: false,
            tactical_resting_qty: Qty(0),
            layer_filled: false,
        },
        accounting: AccountingStatus::Consistent,
        kill: KillMode::Clear,
        protection: ProtectionFacts {
            status: ProtectionStatus::Protected,
            unprotected_since: None,
            realtime_stop_filled: false,
            close_stop: Some(px(99)),
            pinned_eps: cents(25),
        },
        margin: MarginFacts {
            buffer_violated: false,
            feasible_reduce_qty: None,
        },
        thesis: ThesisFacts {
            signals: Vec::new(),
            anchor_risk_active: false,
            close_stop_verdict: CloseStopVerdict::Held,
            scout_unconfirmed: false,
            htf_opposite_confirmed: false,
            htf_latch: false,
            degrade: Default::default(),
            continuation: ContinuationFacts::default(),
        },
        gates: GateFacts::default(),
        fingerprint: FingerprintGrade::Identical,
        target: TargetFacts {
            event,
            alignment,
            runner_fraction: set.scenario.runner_fraction,
            r_unit_px: None,
            zone: ZoneBand {
                lo: px(110),
                hi: px(112),
            },
            eps: cents(25),
            a_pin_f64: 1.0,
            also_accepted: Vec::new(),
            stf_bar: None,
            best_opposite: None,
            tactical_filled_qty: Qty(0),
            round_trip_cost_px: cents(50),
            pyramid_retest: None,
            synthetic_approach: false,
        },
        checkpoint: CheckpointDecision::NotFired,
        advance: AdvanceFacts::default(),
    }
}

/// `manage_decide` fixtures: R7 (⑰), T1_NEAR_REJECT (⑫), REJECT runner (⑦), APPROACH × 3
/// alignments (⑤ ⑬ ⑮).
pub fn build_manage_fixtures(set: &ArmPolicySet) -> Vec<ManageInput> {
    let mut r7 = build_manage_input(TEvent::None, Alignment::With, set);
    r7.thesis.htf_opposite_confirmed = true;
    // NEUTRAL: from engine v64 the WITH column holds on a near reject (D-92), so arm ⑫ would not
    // move the fixture there.
    let mut near = build_manage_input(TEvent::NearReject, Alignment::Neutral, set);
    near.position.tactical_resting_qty = Qty(40_000_000);
    near.target.stf_bar = Some(StfBar {
        high: Px(109 * E8 + 80_000_000),
        low: Px(108 * E8 + 60_000_000),
        close: Px(108 * E8 + 80_000_000),
    });
    let mut reject = build_manage_input(TEvent::Reject, Alignment::With, set);
    reject.thesis.continuation.latest_trail_swing = Some(Px(100 * E8 + 20_000_000));
    let mut fixtures = vec![r7, near, reject];
    for alignment in [Alignment::With, Alignment::Neutral, Alignment::Against] {
        fixtures.push(build_manage_input(TEvent::Approach, alignment, set));
    }
    fixtures
}

pub fn build_fixture_tape(set: &ArmPolicySet) -> FixtureResult<Vec<String>> {
    let mut tape = vec![
        evaluate_budgets(set)?,
        evaluate_target_plans(set)?,
        evaluate_gate(set, px(110))?,
        evaluate_gate(set, Px(101 * E8 + 60_000_000))?,
        evaluate_range_ranks(set),
    ];
    for input in build_manage_fixtures(set) {
        tape.push(format!("{:?}", manage_decide(&input, &set.management)?));
    }
    Ok(tape)
}

pub fn compute_fixture_hash(set: &ArmPolicySet) -> FixtureResult<Digest32> {
    let mut chain = DecisionChain::genesis(&RunKey(Digest32([7; 32])));
    for (seq, output) in build_fixture_tape(set)?.iter().enumerate() {
        chain.push(u64::try_from(seq)? + 1, transition_digest(output)?)?;
    }
    Ok(chain.head)
}
