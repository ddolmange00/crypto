//! Campaign ledger: partial fills, fees, funding, realized / unrealized PnL and the accounting
//! identities in exact Money e16 (PLAN I30 C70-07 · C70-08; STRATEGY §9 EXEC-00 · EXEC-04 ·
//! ACCOUNT-01; §12 PARAM-00 `fees` · `cost.funding_fallback`; T15 T21c T24c). Prices and
//! quantities are synthetic; amounts in USDT.
use crypto_campaign::accounting::{
    AccountingError, CampaignLedger, EquityClaim, FillTarget, FundingBasis, FundingSettlement,
    Identity, LedgerFill, Liquidity, ReduceCause, ReduceScope,
};
use crypto_campaign::protection_debt::ProtectionDebtBook;
use crypto_campaign::reservation::{
    CampaignBudget, LegReservation, ReleaseReason, ReservationError, ReservationPolicy,
};
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::num::{CashFlow, E8, Money, Px, Qty, Rate, Ts, settle_cash_flow};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, ShadowFill, ShadowFillFields};
use crypto_domain::symbol::{Side, Symbol};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::risk_geometry::FeeSchedule;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
type TestResult = Fallible<()>;

const CAMPAIGN: CampaignId = CampaignId(7);
const SCOUT: LayerKind = LayerKind::Build(EntryStage::Scout);
const CONFIRMATION: LayerKind = LayerKind::Build(EntryStage::Confirmation);

fn fees() -> FeeSchedule {
    ScenarioPolicy::v3_initial().fees
}

fn usdt(amount: i128) -> Money {
    Money(amount * i128::from(E8) * i128::from(E8))
}

fn px(units: i64) -> Px {
    Px(units * E8)
}

/// Shadow fill whose fee is the §5-2 paid fee of its own notional.
fn shadow(qty: Qty, price: Px, liquidity: Liquidity, at: i64) -> Fallible<ShadowFill> {
    let rate = match liquidity {
        Liquidity::Maker => fees().maker,
        Liquidity::Taker => fees().taker,
    };
    let fee = settle_cash_flow(Money::notional(price, qty), rate, CashFlow::Pay)?;
    Ok(ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([1; 32]),
        qty,
        px: price,
        fee,
        arm: FillArm::Tob,
        filled_at: Ts(at),
        late: false,
    })?)
}

fn increase(layer: u64, kind: LayerKind) -> FillTarget {
    FillTarget::Increase {
        layer_id: LayerId(layer),
        kind,
        u_px: px(1),
    }
}

const REDUCE_ALL: FillTarget = FillTarget::Reduce {
    scope: ReduceScope::Campaign,
    cause: ReduceCause::Voluntary,
};

fn book(
    ledger: &mut CampaignLedger,
    fill: &ShadowFill,
    target: FillTarget,
    liquidity: Liquidity,
) -> Result<crypto_campaign::accounting::FillPosting, AccountingError> {
    ledger.record_fill(LedgerFill {
        fill,
        target,
        liquidity,
        decision_mid: None,
    })
}

#[test]
fn t21c_partial_fill_owes_protection_and_blocks_new_risk_until_rearmed() -> TestResult {
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    let mut debt = ProtectionDebtBook::new();
    let scout = shadow(Qty(40_000_000), px(100), Liquidity::Maker, 1)?;
    let posting = book(&mut ledger, &scout, increase(1, SCOUT), Liquidity::Maker)?;
    ledger.apply_debt_posting(posting.debt, &mut debt, Ts(1))?;
    debt.record_protection_ack(CAMPAIGN, Qty(40_000_000), Ts(2))?;
    assert!(debt.evaluate_risk_increase()?.is_ok());

    // CONFIRMATION fills 0.15 of its 0.35: the new quantity has no acknowledged stop yet.
    let partial = shadow(Qty(15_000_000), px(99), Liquidity::Maker, 3)?;
    let posting = book(
        &mut ledger,
        &partial,
        increase(2, CONFIRMATION),
        Liquidity::Maker,
    )?;
    ledger.apply_debt_posting(posting.debt, &mut debt, Ts(3))?;
    let block = debt
        .evaluate_risk_increase()?
        .expect_err("uncovered partial fill blocks new risk");
    assert_eq!(block.debts[0].unprotected_qty, Qty(15_000_000));
    assert_eq!(ledger.open_qty(), Qty(55_000_000));

    // Reconcile / clean-up first: a reduce-only fill still books while indebted …
    let reduce = shadow(Qty(5_000_000), px(101), Liquidity::Taker, 4)?;
    let posting = book(&mut ledger, &reduce, REDUCE_ALL, Liquidity::Taker)?;
    ledger.apply_debt_posting(posting.debt, &mut debt, Ts(4))?;
    // … and the stop re-armed on the whole inventory lifts the block.
    debt.record_protection_ack(CAMPAIGN, ledger.open_qty(), Ts(5))?;
    assert!(debt.evaluate_risk_increase()?.is_ok());
    ledger.validate_identities()?;
    Ok(())
}

#[test]
fn t24c_slippage_charged_a_second_time_breaks_the_wallet_identity() -> TestResult {
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    // Decision mid 100.00, filled 100.05: the slippage is inside the fill price.
    let entry = shadow(Qty(E8), Px(100 * E8 + 5_000_000), Liquidity::Maker, 1)?;
    ledger.record_fill(LedgerFill {
        fill: &entry,
        target: increase(1, SCOUT),
        liquidity: Liquidity::Maker,
        decision_mid: Some(px(100)),
    })?;
    let exit = shadow(Qty(E8), px(101), Liquidity::Taker, 2)?;
    ledger.record_fill(LedgerFill {
        fill: &exit,
        target: REDUCE_ALL,
        liquidity: Liquidity::Taker,
        decision_mid: Some(Px(101 * E8 + 2_000_000)),
    })?;
    let slippage = Money::notional(Px(5_000_000), Qty(E8));
    let honest = Money::notional(Px(95_000_000), Qty(E8))
        .checked_sub(entry.fee)?
        .checked_sub(exit.fee)?;
    ledger.assess_equity_claim(EquityClaim {
        wallet_delta: honest,
    })?;
    let double_counted = honest.checked_sub(slippage)?;
    assert_eq!(
        ledger.assess_equity_claim(EquityClaim {
            wallet_delta: double_counted
        }),
        Err(AccountingError::IdentityBroken {
            identity: Identity::WalletClaim,
            left: double_counted.0,
            right: honest.0,
        })
    );
    // The mid-based execution cost is a separate diagnostic, outside the identities.
    assert_eq!(
        ledger.execution_cost_vs_mid(),
        Money::notional(Px(7_000_000), Qty(E8))
    );
    ledger.validate_at_mark(px(101))?;
    Ok(())
}

#[test]
fn a_fee_booked_on_the_cumulative_quantity_of_a_partial_fill_is_refused() -> TestResult {
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    let cumulative = shadow(Qty(50_000_000), px(100), Liquidity::Maker, 1)?;
    let partial = ShadowFill::try_from(ShadowFillFields {
        qty: Qty(30_000_000),
        ..*cumulative
    })?;
    let refused = book(&mut ledger, &partial, increase(1, SCOUT), Liquidity::Maker);
    assert!(matches!(refused, Err(AccountingError::FeeMismatch { .. })));
    assert_eq!(ledger.open_qty(), Qty(0), "a refused fill books nothing");
    Ok(())
}

#[test]
fn a_campaign_reduce_takes_layers_pro_rata_and_never_overstates_realized_pnl() -> TestResult {
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    // Layer 1: 0.3 @ 100 + 0.7 @ 100.00000001 (basis not a multiple of its quantity).
    for (qty, price) in [(30_000_000, px(100)), (70_000_000, Px(100 * E8 + 1))] {
        let fill = shadow(Qty(qty), price, Liquidity::Maker, 1)?;
        book(&mut ledger, &fill, increase(1, SCOUT), Liquidity::Maker)?;
    }
    let second = shadow(Qty(2 * E8), px(110), Liquidity::Maker, 2)?;
    book(
        &mut ledger,
        &second,
        increase(2, CONFIRMATION),
        Liquidity::Maker,
    )?;
    let basis_before = ledger.layer(LayerId(1)).map(|layer| layer.open_basis);

    let reduce = shadow(Qty(E8 + 1), px(120), Liquidity::Taker, 3)?;
    book(&mut ledger, &reduce, REDUCE_ALL, Liquidity::Taker)?;
    let first = ledger.layer(LayerId(1)).copied().ok_or("layer 1")?;
    let other = ledger.layer(LayerId(2)).copied().ok_or("layer 2")?;
    // 1.00000001 × 1/3 and × 2/3 floored; the one leftover unit goes to the lower layer id.
    assert_eq!(first.open_qty, Qty(E8 - 33_333_334));
    assert_eq!(other.open_qty, Qty(2 * E8 - 66_666_667));
    // Removed basis rounds up for a long: removed × open ≥ basis × q (realized never overstated).
    let basis_before = basis_before.ok_or("basis")?.0;
    let removed = basis_before - first.open_basis.0;
    assert!(removed * i128::from(E8) >= basis_before * 33_333_334);
    ledger.validate_at_mark(px(95))?;

    // Closing the rest leaves no basis: realized − fees = the equity delta from cash flows alone.
    let close = shadow(ledger.open_qty(), px(90), Liquidity::Taker, 4)?;
    book(&mut ledger, &close, REDUCE_ALL, Liquidity::Taker)?;
    assert_eq!(ledger.open_basis()?, Money(0));
    assert_eq!(
        ledger.compute_equity_delta(px(1))?,
        ledger.realized()?.checked_sub(ledger.fees_paid())?
    );
    Ok(())
}

#[test]
fn layer_and_inventory_averages_round_to_the_less_favourable_side() -> TestResult {
    let averages = |side| -> Fallible<(Px, Option<Px>)> {
        let mut ledger = CampaignLedger::open(CAMPAIGN, side, fees());
        for (qty, price) in [(E8, px(100)), (2 * E8, Px(100 * E8 + 1))] {
            let fill = shadow(Qty(qty), price, Liquidity::Maker, 1)?;
            book(&mut ledger, &fill, increase(1, SCOUT), Liquidity::Maker)?;
        }
        Ok((ledger.layers()?[0].avg_px, ledger.open_average()?))
    };
    // Exact average 100.000000006̅: a long books 100.00000001, a short 100.00000000.
    let long = Px(100 * E8 + 1);
    assert_eq!(averages(Side::Long)?, (long, Some(long)));
    assert_eq!(averages(Side::Short)?, (px(100), Some(px(100))));
    Ok(())
}

#[test]
fn funding_is_paid_rounded_up_received_rounded_down_and_a_missing_rate_is_tagged() -> TestResult {
    let fallback = ScenarioPolicy::v3_initial().funding_fallback;
    let mark = Px(60_000 * E8 + 1);
    let settle = |side, rate| -> Fallible<_> {
        let mut ledger = CampaignLedger::open(CAMPAIGN, side, fees());
        let fill = shadow(Qty(33_333_333), px(60_000), Liquidity::Maker, 1)?;
        book(&mut ledger, &fill, increase(1, SCOUT), Liquidity::Maker)?;
        let entry = ledger
            .record_funding(
                FundingSettlement {
                    at: Ts(2),
                    mark,
                    rate,
                },
                fallback,
            )?
            .ok_or("inventory is held")?;
        ledger.validate_at_mark(mark)?;
        Ok(entry)
    };
    let positive = Some(Rate(10_000));
    let long = settle(Side::Long, positive)?;
    let short = settle(Side::Short, positive)?;
    assert!(long.amount.0 > 0 && short.amount.0 < 0);
    assert_eq!(
        long.amount.0 + short.amount.0,
        1,
        "the inexact amount rounds against the account on both sides"
    );
    assert!(settle(Side::Long, Some(Rate(-10_000)))?.amount.0 < 0);
    for side in [Side::Long, Side::Short] {
        let assumed = settle(side, None)?;
        assert_eq!(assumed.basis, FundingBasis::FallbackAssumed);
        assert_eq!(assumed.amount, long.amount, "missing rate = fallback paid");
    }
    let mut flat = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    let none = FundingSettlement {
        at: Ts(1),
        mark,
        rate: positive,
    };
    assert_eq!(flat.record_funding(none, fallback)?, None);
    Ok(())
}

#[test]
fn a_fill_outside_the_layer_contract_is_refused_at_booking() -> TestResult {
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    let fill = shadow(Qty(E8), px(100), Liquidity::Maker, 1)?;
    let third_add = increase(4, LayerKind::Pyramid(3));
    assert!(matches!(
        book(&mut ledger, &fill, third_add, Liquidity::Maker),
        Err(AccountingError::Contract(_))
    ));
    assert_eq!(ledger.open_qty(), Qty(0), "nothing booked");
    Ok(())
}

#[test]
fn a_funding_fallback_that_is_not_a_positive_paid_rate_is_refused() -> TestResult {
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    let fill = shadow(Qty(E8), px(100), Liquidity::Maker, 1)?;
    book(&mut ledger, &fill, increase(1, SCOUT), Liquidity::Maker)?;
    let settlement = FundingSettlement {
        at: Ts(2),
        mark: px(100),
        rate: None,
    };
    for fallback in [Rate(0), Rate(-10_000)] {
        assert_eq!(
            ledger.record_funding(settlement, fallback),
            Err(AccountingError::FundingFallbackNotPositive(fallback))
        );
    }
    assert!(ledger.funding_entries().is_empty());
    Ok(())
}

fn request(layer: u64, stage_fraction: Rate) -> Fallible<CapitalRequest> {
    Ok(CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LayerId(layer),
        symbol: Symbol::BTC,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction,
        limit_px: px(100),
        emergency_px: px(95),
        intent_hash: Digest32([u8::try_from(layer)?; 32]),
        requested_at: Ts(0),
    })?)
}

fn leg(layer: u64, units: i64) -> LegReservation {
    LegReservation {
        reservation_id: ReservationId(layer),
        layer_id: LayerId(layer),
        qty: Qty(units * E8),
        u_px: px(1),
        leg_cost: Money(0),
    }
}

#[test]
fn filled_risk_reconciles_after_cancel_without_reopening_the_released_grant() -> TestResult {
    let policy = ReservationPolicy::INITIAL;
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        usdt(100),
        &[EntryStage::Scout, EntryStage::Confirmation],
        policy,
    )?;
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees());
    budget.reserve_stage(
        EntryStage::Scout,
        &request(1, policy.stage_split.scout)?,
        leg(1, 40),
    )?;
    for units in [25, 15] {
        let fill = shadow(Qty(units * E8), px(100), Liquidity::Maker, 1)?;
        budget.record_fill(ReservationId(1), fill.qty, px(1))?;
        book(&mut ledger, &fill, increase(1, SCOUT), Liquidity::Maker)?;
    }
    budget.release(ReservationId(1), ReleaseReason::Completed)?;
    ledger.validate_against_budget(&budget)?;

    budget.reserve_stage(
        EntryStage::Confirmation,
        &request(2, policy.stage_split.confirmation)?,
        leg(2, 35),
    )?;
    let original_release = budget.release(ReservationId(2), ReleaseReason::Cancelled)?;
    // A fill that raced the cancel is real inventory (EXEC-04): the ledger books it, the budget
    // cannot use its normal open-reservation path, so R0 RECONCILE detects the mismatch until
    // the original grant's late cumulative settlement is recorded.
    let late = ShadowFill::try_from(ShadowFillFields {
        intent_hash: request(2, policy.stage_split.confirmation)?.intent_hash,
        late: true,
        ..shadow(Qty(5 * E8), px(99), Liquidity::Maker, 2)?.into_fields()
    })?;
    book(
        &mut ledger,
        &late,
        increase(2, CONFIRMATION),
        Liquidity::Maker,
    )?;
    assert_eq!(
        budget.record_fill(ReservationId(2), late.qty, px(1)),
        Err(ReservationError::UnknownReservation(ReservationId(2)))
    );
    assert!(matches!(
        ledger.validate_against_budget(&budget),
        Err(AccountingError::IdentityBroken {
            identity: Identity::BuildRiskFilled,
            ..
        })
    ));
    assert_eq!(
        budget.reconcile_released_fill(
            ReservationId(2),
            late.intent_hash,
            late.qty,
            Money::notional(px(1), late.qty)
        )?,
        usdt(5)
    );
    ledger.validate_against_budget(&budget)?;
    assert_eq!(budget.outstanding_risk()?, Money(0));
    assert_eq!(
        budget.released_reservation(ReservationId(2)),
        Some(&original_release)
    );
    assert_eq!(
        budget.stage_status(EntryStage::Confirmation),
        Some(crypto_campaign::reservation::StageStatus::Closed(
            ReleaseReason::Cancelled
        ))
    );
    assert_eq!(
        budget.reconcile_released_fill(
            ReservationId(2),
            late.intent_hash,
            late.qty,
            Money::notional(px(1), late.qty)
        )?,
        Money(0)
    );
    ledger.validate_against_budget(&budget)?;
    Ok(())
}

/// xorshift64* — deterministic, no `rand` (ARCHITECTURE §5-8).
struct Sequence(u64);

impl Sequence {
    fn next(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    fn below(&mut self, bound: u64) -> i64 {
        i64::try_from(self.next() % bound).unwrap_or_default()
    }
}

const KINDS: [LayerKind; 4] = [
    LayerKind::Build(EntryStage::Scout),
    LayerKind::Build(EntryStage::Confirmation),
    LayerKind::Build(EntryStage::Conviction),
    LayerKind::Pyramid(1),
];

fn random_step(ledger: &mut CampaignLedger, sequence: &mut Sequence, at: i64) -> TestResult {
    let price = Px(95 * E8 + sequence.below(10 * E8 as u64));
    let open = ledger.open_qty().0;
    let choice = sequence.below(10);
    if open == 0 || choice < 4 {
        let layer = sequence.below(4);
        let qty = Qty(1 + sequence.below(3 * E8 as u64));
        let kind = KINDS[usize::try_from(layer)?];
        let fill = shadow(qty, price, Liquidity::Maker, at)?;
        let target = FillTarget::Increase {
            layer_id: LayerId(u64::try_from(layer)?),
            kind,
            u_px: Px(E8 + layer),
        };
        book(ledger, &fill, target, Liquidity::Maker)?;
    } else if choice < 8 {
        let open_layers: Vec<_> = ledger
            .layer_books()
            .filter(|layer| layer.open_qty.0 > 0)
            .copied()
            .collect();
        let (scope, cap) = if choice < 6 {
            (ReduceScope::Campaign, open)
        } else {
            let layer = open_layers[usize::try_from(sequence.below(open_layers.len() as u64))?];
            (ReduceScope::Layer(layer.layer_id), layer.open_qty.0)
        };
        let qty = Qty(1 + sequence.below(u64::try_from(cap)?));
        let fill = shadow(qty, price, Liquidity::Taker, at)?;
        let cause = if choice == 7 {
            ReduceCause::ProtectionStop
        } else {
            ReduceCause::Voluntary
        };
        book(
            ledger,
            &fill,
            FillTarget::Reduce { scope, cause },
            Liquidity::Taker,
        )?;
    } else {
        let rate = (choice == 8).then(|| Rate(sequence.below(40_001) - 20_000));
        let settlement = FundingSettlement {
            at: Ts(at),
            mark: price,
            rate,
        };
        ledger.record_funding(settlement, ScenarioPolicy::v3_initial().funding_fallback)?;
    }
    ledger.validate_at_mark(Px(90 * E8 + sequence.below(20 * E8 as u64)))?;
    Ok(())
}

#[test]
fn identities_hold_over_random_fill_sequences_and_a_flat_campaign_has_no_basis() -> TestResult {
    for seed in 1..=24_u64 {
        let side = if seed % 2 == 0 {
            Side::Long
        } else {
            Side::Short
        };
        let mut ledger = CampaignLedger::open(CampaignId(seed), side, fees());
        let mut sequence = Sequence(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15));
        for step in 0..160 {
            random_step(&mut ledger, &mut sequence, step)?;
        }
        if ledger.open_qty().0 > 0 {
            let close = shadow(ledger.open_qty(), px(100), Liquidity::Taker, 999)?;
            book(&mut ledger, &close, REDUCE_ALL, Liquidity::Taker)?;
        }
        let layer_open: i64 = ledger.layer_books().map(|layer| layer.open_qty.0).sum();
        assert_eq!((ledger.open_qty(), layer_open), (Qty(0), 0));
        assert_eq!(ledger.open_basis()?, Money(0));
        assert_eq!(ledger.unrealized(px(123))?, Money(0));
        let net = ledger
            .realized()?
            .checked_sub(ledger.fees_paid())?
            .checked_sub(ledger.funding_paid()?)?;
        assert_eq!(ledger.compute_equity_delta(px(77))?, net);
        assert_eq!(ledger.compute_wallet_delta()?, net);
    }
    Ok(())
}
