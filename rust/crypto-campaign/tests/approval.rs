//! Allocation, one-shot approval, kill epoch, genesis authority and protection debt (PLAN I29
//! C60-06 · C60-07; STRATEGY §5 「5심볼 동시 신호 배분」 · §8 RISK-00 2 · 3 · 5 · RISK-06 ·
//! §6-3; T19 T23 T43 T44 T73 T127; golden `add_risk_gate` rows of the approval axes). Amounts in
//! USDT; values are synthetic except the golden rows.
#[allow(dead_code)] // shared golden reader (primitive_golden.rs); only part of it is used here
mod golden_json;

use std::cmp::Reverse;

use crypto_campaign::approval::{
    AllocationCandidate, AllocationVerdict, ApprovalError, ApprovalRefusal, EffectRefusal,
    IncreaseContext, MarginBook, RiskApproval, SpentIntents, allocate, approve_risk_increase,
};
use crypto_campaign::feasibility::MarginClaim;
use crypto_campaign::protection_debt::{ProtectionDebt, ProtectionDebtBook};
use crypto_campaign::reservation::{
    CampaignBudget, LegReservation, ReleaseReason, ReservationPolicy,
};
use crypto_domain::authority::{AuthorityState, AuthorityStateFields, KillMode};
use crypto_domain::capital::{
    CapitalGrant, CapitalGrantFields, CapitalRequest, CapitalRequestFields, DenialReason,
    FeasibilityChecks, Multipliers,
};
use crypto_domain::error::ContractError;
use crypto_domain::ids::{
    CampaignId, CardId, Digest32, LayerId, ReservationId, Revision, canonical_digest,
};
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{OrderIntent, OrderIntentBody};
use crypto_domain::symbol::{Side, Symbol, symbol_rank};
use crypto_domain::trend::{Alignment, Rank};
use crypto_scenario::arbitrate::AdmissionKey;
use golden_json::{Json, parse_json};

const CAMPAIGN: CampaignId = CampaignId(1);
const LAYER: LayerId = LayerId(1);
const RESERVATION: ReservationId = ReservationId(1);
const INTENT: Digest32 = Digest32([7; 32]);
const NOW: Ts = Ts(1_000);
const EXPIRY: Ts = Ts(2_000);

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
type TestResult = Fallible<()>;

fn usdt(amount: i128) -> Money {
    Money(amount * i128::from(E8) * i128::from(E8))
}

fn request_for(
    campaign: CampaignId,
    symbol: Symbol,
    side: Side,
    intent: u8,
) -> Result<CapitalRequest, ContractError> {
    let (limit_px, emergency_px) = match side {
        Side::Long => (Px(100 * E8), Px(95 * E8)),
        Side::Short => (Px(100 * E8), Px(105 * E8)),
    };
    CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: campaign,
        layer_id: LAYER,
        symbol,
        side,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: Rate(40_000_000),
        limit_px,
        emergency_px,
        intent_hash: Digest32([intent; 32]),
        requested_at: Ts(0),
    })
}

fn scout_request() -> Result<CapitalRequest, ContractError> {
    request_for(CAMPAIGN, Symbol::BTC, Side::Long, INTENT.0[0])
}

fn authority(kill_epoch: u64, mode: KillMode) -> Result<AuthorityState, ContractError> {
    AuthorityState::try_from(AuthorityStateFields {
        kill_epoch,
        mode,
        reason: "operator".to_string(),
        tripped_at: Ts(0),
        available_at: Ts(0),
    })
}

fn grant(kill_epoch: u64) -> Result<CapitalGrant, ContractError> {
    let pass = true;
    CapitalGrant::try_from(CapitalGrantFields {
        campaign_id: CAMPAIGN,
        layer_id: LAYER,
        qty: Qty(8 * E8),
        feasibility: FeasibilityChecks {
            margin: pass,
            liquidation: pass,
            liquidity: pass,
            min_qty: pass,
            min_notional: pass,
            protection: pass,
            cost_budget: pass,
        },
        reservation_id: RESERVATION,
        kill_epoch,
        intent_hash: INTENT,
        expiry: EXPIRY,
    })
}

/// Campaign budget (R0_plan 100) with the SCOUT stage reserved under `RESERVATION`.
fn reserved_budget() -> Fallible<CampaignBudget> {
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        usdt(100),
        &[
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        ReservationPolicy::INITIAL,
    )?;
    let leg = LegReservation {
        reservation_id: RESERVATION,
        layer_id: LAYER,
        qty: Qty(8 * E8),
        u_px: Px(5 * E8),
        leg_cost: Money(0),
    };
    budget.reserve_stage(EntryStage::Scout, &scout_request()?, leg)?;
    Ok(budget)
}

struct World {
    authority: AuthorityState,
    protection: ProtectionDebtBook,
    budget: CampaignBudget,
    spent: SpentIntents,
}

impl World {
    fn clear(kill_epoch: u64) -> Fallible<World> {
        Ok(World {
            authority: authority(kill_epoch, KillMode::Clear)?,
            protection: ProtectionDebtBook::new(),
            budget: reserved_budget()?,
            spent: SpentIntents::new(),
        })
    }

    fn context(&self) -> IncreaseContext<'_> {
        IncreaseContext {
            authority: &self.authority,
            protection: &self.protection,
            budget: &self.budget,
            spent: &self.spent,
            reconciled: true,
            sized_revision: Revision(3),
            current_revision: Revision(3),
            now: NOW,
        }
    }

    fn approve(&self, kill_epoch: u64) -> Result<RiskApproval, ApprovalError> {
        approve_risk_increase(&scout_request()?, &grant(kill_epoch)?, &self.context())
    }
}

fn refusals(result: Result<RiskApproval, ApprovalError>) -> Fallible<Vec<ApprovalRefusal>> {
    match result {
        Err(ApprovalError::Refused(refusals)) => Ok(refusals),
        other => Err(format!("expected refusals, got {other:?}").into()),
    }
}

fn order_for(approval: &RiskApproval) -> Result<OrderIntent, ContractError> {
    OrderIntent::seal(OrderIntentBody {
        recipe: None,
        package: None,
        campaign_id: CAMPAIGN,
        layer_id: LAYER,
        symbol: Symbol::BTC,
        side: Side::Long,
        qty: approval.qty(),
        reduce_only: false,
        approval_id: Some(approval.approval_id()),
        limit_policy: None,
        created_at: NOW,
    })
}

#[test]
fn t127_genesis_authority_opens_nothing_until_a_kill_clear_is_applied() -> TestResult {
    let mut world = World::clear(1)?;
    world.authority = AuthorityState::genesis(Ts(0));
    assert_eq!(
        refusals(world.approve(1))?,
        vec![ApprovalRefusal::Authority(DenialReason::KillEntries)]
    );
    // KILL_CLEAR applied: epoch 2, CLEAR. A grant minted under genesis stays refused.
    world.authority = authority(2, KillMode::Clear)?;
    assert_eq!(
        refusals(world.approve(1))?,
        vec![ApprovalRefusal::StaleKillEpoch {
            granted: 1,
            current: 2
        }]
    );
    world.approve(2).unwrap();
    Ok(())
}

#[test]
fn t43_kill_while_a_build_stage_waits_refuses_the_increase_and_releases_its_reservation()
-> TestResult {
    for (mode, reason) in [
        (KillMode::Entries, DenialReason::KillEntries),
        (KillMode::Flatten, DenialReason::KillFlatten),
    ] {
        let mut world = World::clear(3)?;
        world.authority = authority(3, mode)?;
        assert_eq!(
            refusals(world.approve(3))?,
            vec![ApprovalRefusal::Authority(reason)]
        );
        let released = world.budget.release_all(ReleaseReason::Killed).unwrap();
        assert_eq!(released.len(), 1);
        assert_eq!(released[0].reservation.reservation_id, RESERVATION);
        // After the operator clears (epoch 4), the killed stage cannot be approved again.
        world.authority = authority(4, KillMode::Clear)?;
        assert_eq!(
            refusals(world.approve(4))?,
            vec![ApprovalRefusal::ReservationNotOpen {
                reservation_id: RESERVATION
            }]
        );
    }
    Ok(())
}

#[test]
fn t44_kill_epoch_rising_after_approval_refuses_the_effect() -> TestResult {
    let mut world = World::clear(2)?;
    let approval = world.approve(2).unwrap();
    let order = order_for(&approval)?;
    // KILL_ENTRIES then KILL_CLEAR between approval and effect: epoch 2 → 4, mode CLEAR again.
    world.authority = authority(4, KillMode::Clear)?;
    assert_eq!(
        approval.into_order_intent().admit(
            &order,
            &world.authority,
            &world.budget,
            &mut world.spent,
            NOW
        ),
        Err(EffectRefusal::StaleKillEpoch {
            approved: 2,
            current: 4
        })
    );
    assert!(!world.spent.contains(&INTENT));
    Ok(())
}

#[test]
fn t19_one_intent_produces_one_economic_effect() -> TestResult {
    let mut world = World::clear(2)?;
    let first = world.approve(2).unwrap();
    let second = world.approve(2).unwrap();
    let (first_order, second_order) = (order_for(&first)?, order_for(&second)?);
    let admitted = first
        .into_order_intent()
        .admit(
            &first_order,
            &world.authority,
            &world.budget,
            &mut world.spent,
            NOW,
        )
        .unwrap();
    assert_eq!(admitted.intent_hash(), INTENT);
    assert_eq!(
        second.into_order_intent().admit(
            &second_order,
            &world.authority,
            &world.budget,
            &mut world.spent,
            NOW
        ),
        Err(EffectRefusal::IntentSpent)
    );
    assert_eq!(
        refusals(world.approve(2))?,
        vec![ApprovalRefusal::IntentSpent]
    );
    Ok(())
}

#[test]
fn protection_debt_blocks_new_risk_until_acknowledged_and_never_blocks_reduction() -> TestResult {
    let mut world = World::clear(2)?;
    let other = CampaignId(7);
    world
        .protection
        .record_entry_fill(other, Qty(3 * E8), Ts(10))
        .unwrap();
    assert_eq!(
        world.protection.outstanding().unwrap(),
        vec![ProtectionDebt {
            campaign_id: other,
            unprotected_qty: Qty(3 * E8),
            since: Ts(10),
        }]
    );
    assert_eq!(
        refusals(world.approve(2))?,
        vec![ApprovalRefusal::ProtectionDebt {
            campaigns: vec![other]
        }]
    );
    // A reduce-only fill applies while indebted; the acknowledged stop then clears the debt.
    world
        .protection
        .record_reduce_fill(other, Qty(E8), Ts(20))
        .unwrap();
    world
        .protection
        .record_protection_ack(other, Qty(2 * E8), Ts(30))
        .unwrap();
    world.approve(2).unwrap();
    // A later partial fill above the acknowledged quantity opens a new debt (T21).
    world
        .protection
        .record_entry_fill(other, Qty(E8), Ts(40))
        .unwrap();
    assert_eq!(
        world.protection.debt(other).unwrap().map(|debt| debt.since),
        Some(Ts(40))
    );
    Ok(())
}

#[test]
fn a_stage_released_after_approval_admits_no_effect() -> TestResult {
    let mut world = World::clear(2)?;
    let approval = world.approve(2)?;
    let order = order_for(&approval)?;
    world.budget.release(RESERVATION, ReleaseReason::Expired)?;
    assert_eq!(
        approval.into_order_intent().admit(
            &order,
            &world.authority,
            &world.budget,
            &mut world.spent,
            NOW
        ),
        Err(EffectRefusal::ReservationNotOpen {
            reservation_id: RESERVATION
        })
    );
    assert!(!world.spent.contains(&INTENT));
    Ok(())
}

#[test]
fn an_acknowledgement_covers_only_the_inventory_held_at_that_time() -> TestResult {
    let mut book = ProtectionDebtBook::new();
    book.record_entry_fill(CAMPAIGN, Qty(10 * E8), Ts(1))?;
    book.record_protection_ack(CAMPAIGN, Qty(15 * E8), Ts(2))?;
    book.record_entry_fill(CAMPAIGN, Qty(5 * E8), Ts(3))?;
    assert_eq!(
        book.outstanding()?,
        vec![ProtectionDebt {
            campaign_id: CAMPAIGN,
            unprotected_qty: Qty(5 * E8),
            since: Ts(3),
        }]
    );
    Ok(())
}

#[test]
fn a_stop_fill_consumes_coverage_by_its_quantity() -> TestResult {
    let mut book = ProtectionDebtBook::new();
    book.record_entry_fill(CAMPAIGN, Qty(10 * E8), Ts(1))?;
    book.record_protection_ack(CAMPAIGN, Qty(6 * E8), Ts(2))?;
    book.record_protection_fill(CAMPAIGN, Qty(4 * E8), Ts(3))?;
    // Inventory 6, remaining stop 2: 4 units owe protection.
    assert_eq!(
        book.debt(CAMPAIGN)?.map(|debt| debt.unprotected_qty),
        Some(Qty(4 * E8))
    );
    Ok(())
}

#[test]
fn approval_lists_every_refused_axis() -> TestResult {
    let mut world = World::clear(2)?;
    world.authority = authority(3, KillMode::Entries)?;
    world
        .protection
        .record_entry_fill(CAMPAIGN, Qty(E8), Ts(5))
        .unwrap();
    let context = IncreaseContext {
        reconciled: false,
        sized_revision: Revision(2),
        now: Ts(EXPIRY.0 + 1),
        ..world.context()
    };
    assert_eq!(
        refusals(approve_risk_increase(
            &scout_request()?,
            &grant(2)?,
            &context
        ))?,
        vec![
            ApprovalRefusal::Authority(DenialReason::KillEntries),
            ApprovalRefusal::StaleKillEpoch {
                granted: 2,
                current: 3
            },
            ApprovalRefusal::ProtectionDebt {
                campaigns: vec![CAMPAIGN]
            },
            ApprovalRefusal::Unreconciled,
            ApprovalRefusal::StaleRevision {
                sized: Revision(2),
                current: Revision(3)
            },
            ApprovalRefusal::OutsideValidity {
                requested_at: Ts(0),
                expiry: EXPIRY,
                now: Ts(EXPIRY.0 + 1)
            },
        ]
    );
    Ok(())
}

fn candidate(symbol: Symbol, side: Side, margin_usdt: i128) -> Fallible<AllocationCandidate> {
    let id = u64::from(symbol_rank(symbol)) + 1;
    Ok(AllocationCandidate {
        key: AdmissionKey {
            rank: Rank::Primary,
            alignment: Reverse(Alignment::With),
            net_room_r: Reverse(Rate(E8)),
            stf_rank: 3,
            symbol_rank: symbol_rank(symbol),
            card_id: CardId(id),
        },
        expected_r_e8: None,
        request: request_for(CampaignId(id), symbol, side, u8::try_from(id)?)?,
        qty: Qty(i64::try_from(id)? * E8),
        claim: MarginClaim {
            margin: usdt(margin_usdt),
            expected_fees: usdt(0),
        },
    })
}

fn empty_book() -> MarginBook {
    MarginBook {
        equity_snapshot: usdt(10_000),
        committed: Vec::new(),
    }
}

fn always_feasible(_: &[&AllocationCandidate], _: &AllocationCandidate) -> bool {
    true
}

#[test]
fn t73_five_symbols_with_margin_for_three_admit_the_same_three_on_every_replay() -> TestResult {
    let symbols = [
        Symbol::BTC,
        Symbol::ETH,
        Symbol::SOL,
        Symbol::XRP,
        Symbol::BNB,
    ];
    let forward = symbols
        .iter()
        .map(|symbol| candidate(*symbol, Side::Long, 3_000))
        .collect::<Fallible<Vec<_>>>()?;
    let mut shuffled = forward.clone();
    shuffled.rotate_left(2);
    shuffled.swap(0, 3);
    let first = allocate(forward.clone(), empty_book(), &always_feasible).unwrap();
    let replay = allocate(shuffled, empty_book(), &always_feasible).unwrap();
    assert_eq!(first, replay);
    let admitted: Vec<_> = first.admitted().map(|c| c.request.symbol).collect();
    assert_eq!(admitted, vec![Symbol::BTC, Symbol::ETH, Symbol::SOL]);
    let ranked_out: Vec<_> = first.denials().into_iter().map(|d| d.reason).collect();
    assert_eq!(
        ranked_out,
        vec![
            DenialReason::CapacityRankedOut {
                rank: 4,
                remaining_margin: usdt(1_000)
            },
            DenialReason::CapacityRankedOut {
                rank: 5,
                remaining_margin: usdt(1_000)
            },
        ]
    );
    // Quantities are never shrunk to fit.
    for (row, original) in first.rows.iter().zip(&forward) {
        assert_eq!(row.candidate.qty, original.qty);
    }
    Ok(())
}

/// D-8 ⓐ (engine v63, 2026-10-14 pre-shadow review S-6): with margin for one, the higher
/// entry-score expected R is admitted first even behind on the admission key; equal (or absent)
/// scores keep the admission-key order.
#[test]
fn d8_higher_expected_r_is_admitted_first() -> TestResult {
    let btc = candidate(Symbol::BTC, Side::Long, 6_000)?.with_expected_r(Some(5_000_000));
    let eth = candidate(Symbol::ETH, Side::Long, 6_000)?.with_expected_r(Some(40_000_000));
    let allocation = allocate(vec![btc, eth], empty_book(), &always_feasible).unwrap();
    let admitted: Vec<_> = allocation.admitted().map(|c| c.request.symbol).collect();
    assert_eq!(admitted, vec![Symbol::ETH]);
    let unscored = vec![
        candidate(Symbol::BTC, Side::Long, 6_000)?,
        candidate(Symbol::ETH, Side::Long, 6_000)?,
    ];
    let allocation = allocate(unscored, empty_book(), &always_feasible).unwrap();
    let admitted: Vec<_> = allocation.admitted().map(|c| c.request.symbol).collect();
    assert_eq!(admitted, vec![Symbol::BTC]);
    Ok(())
}

#[test]
fn t23_opposite_directions_still_add_their_margins() -> TestResult {
    let hedged = vec![
        candidate(Symbol::BTC, Side::Long, 6_000)?,
        candidate(Symbol::ETH, Side::Short, 6_000)?,
    ];
    let allocation = allocate(hedged, empty_book(), &always_feasible).unwrap();
    assert_eq!(allocation.rows[0].verdict, AllocationVerdict::Admitted);
    assert_eq!(
        allocation.rows[1].verdict,
        AllocationVerdict::Denied(DenialReason::CapacityRankedOut {
            rank: 2,
            remaining_margin: usdt(4_000)
        })
    );
    Ok(())
}

#[test]
fn joint_liquidation_refusal_is_recorded_and_greedy_continues_to_later_candidates() -> TestResult {
    let candidates = vec![
        candidate(Symbol::BTC, Side::Long, 4_000)?,
        candidate(Symbol::ETH, Side::Long, 7_000)?,
        candidate(Symbol::SOL, Side::Long, 5_000)?,
        candidate(Symbol::XRP, Side::Long, 1_000)?,
    ];
    let sol_liquidates =
        |_: &[&AllocationCandidate], c: &AllocationCandidate| c.request.symbol != Symbol::SOL;
    let allocation = allocate(candidates, empty_book(), &sol_liquidates).unwrap();
    let verdicts: Vec<_> = allocation.rows.iter().map(|r| r.verdict.clone()).collect();
    assert_eq!(
        verdicts,
        vec![
            AllocationVerdict::Admitted,
            AllocationVerdict::Denied(DenialReason::CapacityRankedOut {
                rank: 2,
                remaining_margin: usdt(6_000)
            }),
            AllocationVerdict::Denied(DenialReason::LiqBeforeEmergency),
            AllocationVerdict::Admitted,
        ]
    );
    let committed: Vec<_> = allocation
        .committed_after
        .iter()
        .map(|c| c.margin)
        .collect();
    assert_eq!(committed, vec![usdt(4_000), usdt(1_000)]);
    Ok(())
}

const ADD_CASES: &str =
    include_str!("../../../tests/v3/golden/primitive/add_risk_gate/cases.jsonl");
/// Hash tag turning a legacy `planned_add_leg_id` into the v3 economic intent hash.
const GOLDEN_LEG_TAG: &str = "golden.add_risk_gate.leg";

/// `add_risk_gate` rows whose axes are this gate's (golden_list `v3_owner` approval /
/// protection_debt). `primitive_golden.rs` owns the blended-liquidation and band rows.
/// `symbol_not_allowed` has no v3 input: it excludes BTC by a configured allowlist, while the v3
/// allowlist is the `Symbol` type (CORE 5, ARCHITECTURE §6-3 rule 6, T45) where BTC always belongs.
const GATE_ROWS: &[&str] = &[
    "protection_debt",
    "kill_entries",
    "unknown_orders",
    "unprotected_position",
    "stale_position_version",
    "consumed_leg",
    "intent_expired",
    "accumulated_debt_kill_unknown",
    "protection_debt_short",
    "kill_entries_short",
];
const CONTROL_ROWS: &[&str] = &["control_long_allowed", "control_short_allowed"];

fn golden_int(json: &Json, key: &str) -> Fallible<i64> {
    Ok(i64::try_from(json.get(key)?.int()?)?)
}

/// Golden row → gate inputs: `kill_entries` → KILL_ENTRIES; open quantity filled and the stop
/// acknowledged for `open − protection_debt` (no stop → nothing acknowledged); unknown orders →
/// not reconciled; intent vs position version → sized vs current revision; consumed legs → spent
/// intents; intent window → `requested_at` / `expiry`. Order prices are the helpers' (the band axis
/// is `primitive_golden.rs`'s).
fn golden_verdict(input: &Json) -> Fallible<Result<RiskApproval, ApprovalError>> {
    let (portfolio, position, intent) = (
        input.get("portfolio")?,
        input.get("position")?,
        input.get("intent")?,
    );
    let side = match input.get("side")?.str()? {
        "LONG" => Side::Long,
        "SHORT" => Side::Short,
        other => return Err(format!("side `{other}`").into()),
    };
    let symbol = Symbol::from_binance_um_code(input.get("symbol")?.str()?)?;
    let leg_id = intent.get("planned_add_leg_id")?.str()?;
    let intent_hash = canonical_digest(GOLDEN_LEG_TAG, &leg_id)?;
    let mut world = World::clear(2)?;
    if portfolio.get("kill_entries")?.bool()? {
        world.authority = authority(2, KillMode::Entries)?;
    }
    let open_qty = Qty(golden_int(position, "open_quantity_e8")?);
    world
        .protection
        .record_entry_fill(CAMPAIGN, open_qty, Ts(0))?;
    if position.get("current_stop_e8")? != &Json::Null {
        let debt = Qty(golden_int(portfolio, "protection_debt_quantity_e8")?);
        let covered = open_qty.checked_sub(debt)?;
        world
            .protection
            .record_protection_ack(CAMPAIGN, covered, Ts(0))?;
    }
    for consumed in position.get("consumed_leg_ids")?.arr()? {
        let consumed = consumed.str()?;
        world
            .spent
            .record_spent(canonical_digest(GOLDEN_LEG_TAG, &consumed)?);
    }
    let request = CapitalRequest::try_from(CapitalRequestFields {
        intent_hash,
        requested_at: Ts(golden_int(intent, "created_at_us")?),
        ..request_for(CAMPAIGN, symbol, side, INTENT.0[0])?.into_fields()
    })?;
    let grant = CapitalGrant::try_from(CapitalGrantFields {
        intent_hash,
        expiry: Ts(golden_int(intent, "expires_at_us")?),
        ..grant(2)?.into_fields()
    })?;
    let context = IncreaseContext {
        reconciled: golden_int(position, "unknown_order_count")? == 0,
        sized_revision: Revision(u64::try_from(golden_int(intent, "position_version")?)?),
        current_revision: Revision(u64::try_from(golden_int(position, "position_version")?)?),
        now: Ts(golden_int(input, "now_us")?),
        ..world.context()
    };
    Ok(approve_risk_increase(&request, &grant, &context))
}

/// Whether the v3 refusal for a legacy reason is present; `None` = no v3 axis (D-8 A group heat,
/// reference only per golden_list `deny_superset`).
fn legacy_axis_hit(legacy: &str, refusals: &[ApprovalRefusal]) -> Fallible<Option<bool>> {
    let hit = |axis: &dyn Fn(&ApprovalRefusal) -> bool| Some(refusals.iter().any(axis));
    Ok(match legacy {
        "protection_debt" | "unprotected_position_add" => {
            hit(&|r| matches!(r, ApprovalRefusal::ProtectionDebt { .. }))
        }
        "kill_entries" => hit(&|r| *r == ApprovalRefusal::Authority(DenialReason::KillEntries)),
        "unknown_orders" => hit(&|r| *r == ApprovalRefusal::Unreconciled),
        "position_context_mismatch" | "stale_position_version" => {
            hit(&|r| matches!(r, ApprovalRefusal::StaleRevision { .. }))
        }
        "leg_already_consumed" => hit(&|r| *r == ApprovalRefusal::IntentSpent),
        "intent_stale" => hit(&|r| matches!(r, ApprovalRefusal::OutsideValidity { .. })),
        "portfolio_heat_unknown_stop" => None,
        other => return Err(format!("unmapped legacy reason `{other}`").into()),
    })
}

#[test]
fn add_risk_gate_golden_rows_of_the_approval_axes_are_refused_on_their_axis() -> TestResult {
    let mut seen = 0;
    for line in ADD_CASES.lines().filter(|line| !line.trim().is_empty()) {
        let case = parse_json(line)?;
        let id = case.get("case_id")?.str()?;
        let input = case.get("input")?;
        if CONTROL_ROWS.contains(&id) {
            // Baseline: each deny row differs from its control by the one perturbed axis.
            golden_verdict(input)?.map_err(|error| format!("{id}: {error}"))?;
            seen += 1;
        } else if GATE_ROWS.contains(&id) {
            assert_eq!(case.get("compare")?.str()?, "deny_superset", "{id}");
            let refused = refusals(golden_verdict(input)?)?;
            for legacy in case.get("expected")?.get("reasons")?.arr()? {
                let legacy = legacy.str()?;
                if let Some(hit) = legacy_axis_hit(legacy, &refused)? {
                    assert!(hit, "{id}: `{legacy}` has no v3 refusal in {refused:?}");
                }
            }
            seen += 1;
        }
    }
    assert_eq!(seen, GATE_ROWS.len() + CONTROL_ROWS.len());
    Ok(())
}
