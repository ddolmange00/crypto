//! Funding settlements in the kernel (PLAN I33 C90-02; STRATEGY §9 ACCOUNT-01; §12 PARAM-00
//! `cost.funding_fallback`; `crypto_runtime::kernel::funding`): a held long across a settlement
//! pays `qty × mark × rate` once, at the first barrier at or after the row's `admitted_at` (never
//! before, never twice), at the mark of the minute closing at the settlement instant, and the
//! ledger identities hold; a short receives the mirrored amount through the same ledger path; a
//! MISSING settlement (no coverage, or coverage without the row) books the canon fallback 0.01 %
//! paid at the 8h grid instant once `funding_grace` has passed, flagged `FallbackAssumed`.
mod kernel_fixture;

use crypto_campaign::accounting::{
    CampaignLedger, FillTarget, FundingBasis, FundingSettlement, LedgerFill, Liquidity,
};
use crypto_domain::bar::Bar;
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{CampaignId, Digest32, LayerId};
use crypto_domain::num::{Dur, Money, Px, Qty, Rate, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, ShadowFill, ShadowFillFields};
use crypto_domain::symbol::{Side, Symbol};
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::state::DecisionState;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::{ContextSeries, EMPTY_CONTEXT, FundingPoint};
use crypto_runtime::replay::kernel_stage::account::count_funding_settlements;
use crypto_shadow::costs::{Liquidity as ShadowLiquidity, compute_fill_fee};
use kernel_fixture::*;

/// 2024-07-01T07:55:00Z: five minutes before the 08:00 UTC settlement.
const FIRST_OPEN: i64 = SYNTH_START + 7 * HOUR + 55 * MINUTE;
const SETTLEMENT: i64 = SYNTH_START + 8 * HOUR;
/// 1 BTC.
const QTY_E8: i64 = 100_000_000;
/// 0.01 % per interval (`cost.funding_fallback`, and the observed rate of the test).
const RATE: Rate = Rate(10_000);

fn flat_bars(count: i64) -> Fallible<Vec<Bar>> {
    (0..count)
        .map(|i| minute_bar(FIRST_OPEN + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
        .collect()
}

/// Steps `bars` on a kernel restored with the fixture long campaign; the final decision state.
fn run_held_long(
    config: &KernelConfig,
    bars: &[Bar],
    context: &ContextSeries,
) -> Fallible<DecisionState> {
    let state = long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty: QTY_E8,
            e_rt: 98.0,
            s_close: None,
            first_minute: FIRST_OPEN,
        },
    )?;
    let book = synthetic_book(bars)?;
    let last_close = bars.last().ok_or("bars")?.close_time()?;
    let mut kernel = Kernel::create(
        config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close,
            context,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    for bar in bars {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    Ok(kernel.state().clone())
}

fn observed_context(rows: bool) -> ContextSeries {
    ContextSeries {
        funding_coverage: vec![(Ts(SYNTH_START), Ts(SYNTH_START + 24 * HOUR))],
        funding: if rows {
            vec![FundingPoint {
                funding_time: Ts(SETTLEMENT),
                admitted_at: Ts(SETTLEMENT + MINUTE),
                interval: Dur(8 * HOUR),
                rate: RATE,
            }]
        } else {
            Vec::new()
        },
        ..ContextSeries::default()
    }
}

fn funding_of(state: &DecisionState) -> Fallible<&CampaignLedger> {
    Ok(&state.campaigns.get(&CAMPAIGN).ok_or("campaign")?.ledger)
}

#[test]
fn a_held_long_pays_the_observed_settlement_once_pit_and_the_identities_hold() -> Fallible<()> {
    let config = synthetic_config()?;
    let context = observed_context(true);
    // Barriers through 08:00: the row is admitted at 08:01, nothing is booked yet (PIT).
    let before = run_held_long(&config, &flat_bars(5)?, &context)?;
    assert!(funding_of(&before)?.funding_entries().is_empty());
    assert_eq!(count_funding_settlements(&before), (0, 0));
    // Through 08:01: one observed settlement on the inventory at the 08:00 mark.
    let after = run_held_long(&config, &flat_bars(6)?, &context)?;
    let ledger = funding_of(&after)?;
    let entries = ledger.funding_entries();
    assert_eq!(entries.len(), 1);
    let entry = entries[0];
    assert_eq!(entry.basis, FundingBasis::Observed);
    assert_eq!(entry.at, Ts(SETTLEMENT));
    assert_eq!(entry.rate, RATE);
    let mark = px(100.2);
    assert_eq!(entry.notional, Money::notional(mark, Qty(QTY_E8)));
    // long pays: qty × mark × 0.01 % = 1 × 100.2 × 0.0001 = 0.01002 USDT (e16).
    assert_eq!(entry.amount, Money(100_200_000_000_000));
    assert_eq!(ledger.funding_paid()?, entry.amount);
    ledger.validate_at_mark(mark)?;
    let fee = compute_fill_fee(
        px(100.0),
        Qty(QTY_E8),
        ShadowLiquidity::Maker,
        &config.policies.fees,
    )?;
    assert_eq!(
        ledger.compute_wallet_delta()?,
        Money(-(fee.0 + entry.amount.0)),
        "Wallet = Wallet_0 + realized − fees − funding"
    );
    assert_eq!(
        after.funding_settled.get(&Symbol::BTC),
        Some(&Ts(SETTLEMENT))
    );
    assert_eq!(count_funding_settlements(&after), (1, 0));
    // Later barriers do not book the same settlement again.
    let later = run_held_long(&config, &flat_bars(10)?, &context)?;
    assert_eq!(funding_of(&later)?.funding_entries().len(), 1);
    Ok(())
}

#[test]
fn a_short_receives_the_mirrored_amount_through_the_same_ledger_path() -> Fallible<()> {
    let config = synthetic_config()?;
    let fees = config.policies.scenario.fees;
    let mut ledger = CampaignLedger::open(CampaignId(8), Side::Short, fees);
    let (entry, qty) = (px(100.0), Qty(QTY_E8));
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([6; 32]),
        qty,
        px: entry,
        fee: compute_fill_fee(entry, qty, ShadowLiquidity::Maker, &config.policies.fees)?,
        arm: FillArm::TradeThrough,
        filled_at: Ts(FIRST_OPEN),
        late: false,
    })?;
    ledger.record_fill(LedgerFill {
        fill: &fill,
        target: FillTarget::Increase {
            layer_id: LayerId(1),
            kind: LayerKind::Build(EntryStage::Confirmation),
            u_px: Px(px(102.0).0 - entry.0),
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    })?;
    let mark = px(100.2);
    let received = ledger
        .record_funding(
            FundingSettlement {
                at: Ts(SETTLEMENT),
                mark,
                rate: Some(RATE),
            },
            config.policies.scenario.funding_fallback,
        )?
        .ok_or("inventory")?;
    assert_eq!(received.basis, FundingBasis::Observed);
    assert_eq!(
        received.amount,
        Money(-100_200_000_000_000),
        "short receives"
    );
    ledger.validate_at_mark(mark)?;
    Ok(())
}

#[test]
fn a_missing_settlement_books_the_canon_fallback_at_the_8h_grid_and_is_flagged() -> Fallible<()> {
    let config = synthetic_config()?;
    for (name, context) in [
        ("no coverage", EMPTY_CONTEXT.clone()),
        ("coverage without the row", observed_context(false)),
    ] {
        // Through 08:01: inside `funding_grace` (2 min) an observed row could still arrive.
        let waiting = run_held_long(&config, &flat_bars(6)?, &context)?;
        assert!(
            funding_of(&waiting)?.funding_entries().is_empty(),
            "{name}: nothing before the grace"
        );
        // Through 08:02: the grid instant is MISSING → fallback, paid, flagged.
        let after = run_held_long(&config, &flat_bars(7)?, &context)?;
        let ledger = funding_of(&after)?;
        let entries = ledger.funding_entries();
        assert_eq!(entries.len(), 1, "{name}");
        assert_eq!(entries[0].basis, FundingBasis::FallbackAssumed, "{name}");
        assert_eq!(entries[0].at, Ts(SETTLEMENT), "{name}: the 8h grid instant");
        assert_eq!(entries[0].rate, config.policies.scenario.funding_fallback);
        assert_eq!(
            entries[0].amount,
            Money(100_200_000_000_000),
            "{name}: paid"
        );
        assert_eq!(count_funding_settlements(&after), (1, 1), "{name}");
        ledger.validate_at_mark(px(100.2))?;
        let later = run_held_long(&config, &flat_bars(12)?, &context)?;
        assert_eq!(
            funding_of(&later)?.funding_entries().len(),
            1,
            "{name}: once"
        );
    }
    Ok(())
}
