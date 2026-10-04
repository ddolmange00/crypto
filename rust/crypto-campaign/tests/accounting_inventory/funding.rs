use super::*;
use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::funding::{FundingBasis, FundingMark, FundingSource, FundingSourceFields};
use crypto_domain::num::Dur;
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::Symbol;

fn source(rate: Rate, mark: Px) -> Fallible<FundingSource> {
    Ok(FundingSource::seal(FundingSourceFields {
        source_id: Digest32([0; 32]),
        run_key: crypto_domain::fingerprint::RunKey(Digest32([9; 32])),
        symbol: Symbol::BTC,
        settlement_at: Ts(10 * Dur::MINUTE.0),
        decided_at: Ts(11 * Dur::MINUTE.0),
        rate,
        basis: FundingBasis::Observed,
        rate_available_at: Some(Ts(11 * Dur::MINUTE.0)),
        rate_interval: Dur::HOUR,
        mark: Some(FundingMark {
            minute_open: Ts(9 * Dur::MINUTE.0),
            source: MarkSource::Last1m,
            open: mark,
            high: mark,
            low: mark,
            px: mark,
            official_received_at: None,
        }),
    })?)
}

#[test]
fn correction_rounds_the_full_amount_once_for_both_sides_and_never_credits_receipts() -> Fallible<()>
{
    for side in [Side::Long, Side::Short] {
        for rate in [Rate(10_000_000), Rate(-10_000_000)] {
            let pays = (side == Side::Long) == (rate.0 > 0);
            let source = source(rate, Px(1))?;
            let mut ledger =
                CampaignLedger::open(CampaignId(7), side, ScenarioPolicy::v3_initial().fees);
            let mut budget = CampaignBudget::open(
                CampaignId(7),
                Money(1000),
                &[EntryStage::Confirmation],
                ReservationPolicy::INITIAL,
            )?;
            budget.record_cost(Money(10))?;
            // Full amounts: pay ceil(.1)=1 -> ceil(.3)=1; receive floor(.9)=0 -> floor(1.1)=1.
            let initial = if pays { 1 } else { 9 };
            post(&mut ledger, Qty(initial), Px(1), Ts(1), increase(1))?;
            let original = ledger.record_funding_source(&source)?.ok_or("funding")?;
            budget.reconcile_funding_cost(source.source_id, original.amount)?;
            post(&mut ledger, Qty(2), Px(1), Ts(2), increase(1))?;
            let correction = ledger
                .correct_funding_source(&source)?
                .ok_or("correction")?;
            assert_eq!(correction.delta, Money(if pays { 0 } else { -1 }));
            assert_eq!(
                correction.corrected_amount,
                Money(if pays { 1 } else { -1 })
            );
            let independently_rounded = settle_cash_flow(
                Money(2),
                Rate(10_000_000),
                if pays {
                    CashFlow::Pay
                } else {
                    CashFlow::Receive
                },
            )?;
            assert_ne!(correction.delta.0.abs(), independently_rounded.0);
            assert_eq!(
                budget.reconcile_funding_cost(source.source_id, correction.corrected_amount)?,
                correction.paid_cost_delta
            );
            assert_eq!(budget.cost_spent(), Money(if pays { 11 } else { 10 }));
            assert_eq!(ledger.funding_entries(), &[original]);
            assert!(ledger.correct_funding_source(&source)?.is_none());

            // A late actual stop refunds only this settlement's previous payment.
            post(
                &mut ledger,
                Qty(initial + 2),
                Px(1),
                Ts(3),
                reduce(ReduceScope::Through(Ts(3))),
            )?;
            let correction = ledger
                .correct_funding_source(&source)?
                .ok_or("stop correction")?;
            assert_eq!(correction.corrected_amount, Money(0));
            assert_eq!(
                budget.reconcile_funding_cost(source.source_id, correction.corrected_amount)?,
                Money(if pays { -1 } else { 0 })
            );
            assert_eq!(budget.cost_spent(), Money(10));
            assert_eq!(ledger.funding_paid()?, Money(0));
            assert_eq!(ledger.funding_entries(), &[original]);
            ledger.validate_at_mark(Px(1))?;
        }
    }
    Ok(())
}

#[test]
fn corrections_reconstruct_zero_exposure_partial_reduces_and_settlement_time_boundaries()
-> Fallible<()> {
    for side in [Side::Long, Side::Short] {
        let source = source(Rate(10_000_000), Px(E8))?;
        let at = source.settlement_at;
        let mut ledger =
            CampaignLedger::open(CampaignId(7), side, ScenarioPolicy::v3_initial().fees);
        assert!(ledger.record_funding_source(&source)?.is_none());
        let sign = if side == Side::Long { 1 } else { -1 };
        for (time, qty, expected) in [(at.0 + 1, 5, 0), (at.0, 3, 0), (at.0 - 2, 4, 40_000_000)] {
            post(&mut ledger, Qty(qty), Px(E8), Ts(time), increase(1))?;
            let change = ledger.correct_funding_source(&source)?;
            assert_eq!(change.is_some(), expected != 0);
            assert_eq!(ledger.funding_paid()?, Money(sign * expected));
        }
        post(
            &mut ledger,
            Qty(2),
            Px(E8),
            Ts(at.0 - 1),
            reduce(ReduceScope::Through(Ts(at.0 - 1))),
        )?;
        let partial = ledger
            .correct_funding_source(&source)?
            .ok_or("partial correction")?;
        assert_eq!(partial.inventory, Qty(2));
        assert_eq!(partial.delta, Money(-sign * 20_000_000));
        assert_eq!(ledger.open_qty(), Qty(10));
        assert_eq!(ledger.funding_paid()?, Money(sign * 20_000_000));
        assert!(
            ledger.funding_entries().is_empty(),
            "zero-exposure original stays unchanged"
        );
        assert!(ledger.correct_funding_source(&source)?.is_none());
        ledger.validate_at_mark(Px(E8))?;
    }
    Ok(())
}
