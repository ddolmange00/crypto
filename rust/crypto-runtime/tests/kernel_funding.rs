//! Funding settlements in the kernel (PLAN I33 C90-02; STRATEGY §9 ACCOUNT-01; §12 PARAM-00
//! `cost.funding_fallback`; `crypto_runtime::kernel::funding`): a held long across a settlement
//! pays `qty × mark × rate` once, at the first barrier at or after the row's `admitted_at` (never
//! before, never twice), at the mark of the minute closing at the settlement instant, and the
//! ledger identities hold; a short receives the mirrored amount through the same ledger path; a
//! MISSING settlement (no coverage, or coverage without the row) books the canon fallback 0.01 %
//! paid at the 8h grid instant once the fallback wait (11 min, M-7) has passed, flagged
//! `FallbackAssumed`.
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

#[test]
fn historical_funding_mark_never_reads_a_later_confirmed_close() -> Fallible<()> {
    use crypto_runtime::kernel::symbol::SymbolLane;
    let config = synthetic_config()?;
    let bars = [
        minute_bar(SETTLEMENT - MINUTE, 100.0, 100.0, 100.0, 100.0)?,
        minute_bar(SETTLEMENT, 200.0, 200.0, 200.0, 200.0)?,
    ];
    let book = synthetic_book(&bars)?;
    let mut lane = SymbolLane::create(
        &config,
        SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: bars[0].open_time,
            last_close: bars[1].close_time()?,
            context: &EMPTY_CONTEXT,
        },
    )?;
    for bar in &bars {
        lane.feed.apply_minute(bar)?;
    }
    assert!(
        lane.marks.is_empty(),
        "retained mark evidence is unavailable"
    );
    assert_eq!(lane.read_mark_close_at(Ts(SETTLEMENT)), Some(px(100.0)));
    assert_eq!(lane.read_mark_close_at(Ts(SETTLEMENT - 1)), None);
    assert_eq!(
        lane.read_mark_close_at(Ts(SETTLEMENT + MINUTE - 1)),
        Some(px(100.0))
    );
    assert_eq!(
        lane.read_mark_close_at(Ts(SETTLEMENT + MINUTE)),
        Some(px(200.0))
    );
    let step = bar_step(&bars[0])?;
    let inputs = crypto_runtime::kernel::event::sort_step_events(&step.batch, &step.payloads)?;
    lane.record_marks(&inputs, bars[1].close_time()?);
    assert!(lane.marks.contains_key(&bars[0].open_time));
    lane.record_marks(
        &crypto_runtime::kernel::event::StepInputs::default(),
        Ts(SETTLEMENT + 24 * HOUR + MINUTE),
    );
    assert!(
        lane.marks.is_empty(),
        "the old mark was actually retained out"
    );
    assert_eq!(lane.read_mark_close_at(Ts(SETTLEMENT)), Some(px(100.0)));
    lane.feed.apply_minute(&minute_bar(
        SETTLEMENT + 24 * HOUR,
        300.0,
        300.0,
        300.0,
        300.0,
    )?)?;
    assert_eq!(lane.read_mark_close_at(Ts(SETTLEMENT)), None);
    Ok(())
}

#[test]
fn retained_mark_minutes_are_bounded_by_close_and_keep_official_priority() -> Fallible<()> {
    use crypto_runtime::kernel::symbol::SymbolLane;
    use crypto_shadow::protection::{MarkBar, MarkMinute, OfficialMark};
    let config = synthetic_config()?;
    let bars = flat_bars(6)?;
    let book = synthetic_book(&bars)?;
    let mut lane = SymbolLane::create(
        &config,
        SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: bars[0].open_time,
            last_close: bars[5].close_time()?,
            context: &EMPTY_CONTEXT,
        },
    )?;
    for (open, official, last) in [
        (SETTLEMENT - MINUTE, 110.0, 105.0),
        (SETTLEMENT, 210.0, 205.0),
    ] {
        let flat = |price| MarkBar {
            open: px(price),
            high: px(price),
            low: px(price),
            close: px(price),
        };
        lane.marks.insert(
            Ts(open),
            MarkMinute {
                open_time: Ts(open),
                ws: None,
                sampled: None,
                official: Some(OfficialMark {
                    bar: flat(official),
                    received_at: Ts(SETTLEMENT + MINUTE),
                }),
                last: Some(flat(last)),
            },
        );
    }
    assert_eq!(lane.read_mark_close_at(Ts(SETTLEMENT - 1)), None);
    assert_eq!(lane.read_mark_close_at(Ts(SETTLEMENT)), Some(px(110.0)));
    assert_eq!(
        lane.read_mark_close_at(Ts(SETTLEMENT + MINUTE - 1)),
        Some(px(110.0))
    );
    assert_eq!(
        lane.read_mark_close_at(Ts(SETTLEMENT + MINUTE)),
        Some(px(210.0))
    );
    lane.marks
        .get_mut(&Ts(SETTLEMENT - MINUTE))
        .ok_or("mark")?
        .official = None;
    assert_eq!(lane.read_mark_close_at(Ts(SETTLEMENT)), Some(px(105.0)));
    Ok(())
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

#[test]
fn a_delayed_settlement_between_closes_books_the_earlier_price_in_the_kernel() -> Fallible<()> {
    let config = synthetic_config()?;
    let mut context = observed_context(true);
    context.funding[0].funding_time = Ts(SETTLEMENT + MINUTE / 2);
    let mut bars = flat_bars(5)?;
    bars.push(minute_bar(SETTLEMENT, 200.0, 200.0, 200.0, 200.0)?);
    let state = run_held_long(&config, &bars, &context)?;
    let ledger = funding_of(&state)?;
    let entries = ledger.funding_entries();
    assert_eq!(entries.len(), 1);
    assert_eq!(entries[0].at, Ts(SETTLEMENT + MINUTE / 2));
    assert_eq!(entries[0].basis, FundingBasis::Observed);
    assert_eq!(entries[0].notional, Money::notional(px(100.2), Qty(QTY_E8)));
    assert_eq!(entries[0].amount, Money(100_200_000_000_000));
    assert_eq!(
        state.funding_settled.get(&Symbol::BTC),
        Some(&entries[0].at)
    );
    ledger.validate_at_mark(px(200.0))?;
    Ok(())
}

fn funding_of(state: &DecisionState) -> Fallible<&CampaignLedger> {
    Ok(&state.campaigns.get(&CAMPAIGN).ok_or("campaign")?.ledger)
}

#[test]
fn zero_exposure_still_records_the_original_funding_selection_once() -> Fallible<()> {
    let config = synthetic_config()?;
    // Through 08:12: past the fallback wait (M-7).
    let bars = flat_bars(17)?;
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(FIRST_OPEN),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    let mut settlements = Vec::new();
    for bar in &bars {
        let step = bar_step(bar)?;
        settlements.extend(
            kernel
                .step(&step.batch, &step.payloads)?
                .into_iter()
                .filter(|row| {
                    row.kind == crypto_domain::transition::DurableTransitionKind::FundingSettled
                }),
        );
    }
    assert!(kernel.state().campaigns.is_empty());
    assert_eq!(
        kernel.state().funding_settled.get(&Symbol::BTC),
        Some(&Ts(SETTLEMENT))
    );
    assert_eq!(
        settlements.len(),
        1,
        "watermark alone does not preserve the selected evidence"
    );
    let payload = &settlements[0].payload;
    assert_eq!(payload["source"]["basis"], "FALLBACK_ASSUMED");
    assert_eq!(payload["source"]["rate"], RATE.0);
    assert_eq!(payload["source"]["mark"]["px"], px(100.2).0);
    assert_eq!(payload["postings"], serde_json::json!([]));
    Ok(())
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
    let source = after.funding_sources.get(&Symbol::BTC).ok_or("source")?;
    assert_eq!(entry.source_id, Some(source.source_id));
    assert_eq!(entry.mark, source.mark.ok_or("mark")?.px);
    assert_eq!(entry.inventory, Qty(QTY_E8));
    assert_eq!(source.rate_available_at, Some(Ts(SETTLEMENT + MINUTE)));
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
        // Through 08:10: inside the fallback wait (11 min, M-7) an observed row could still arrive.
        let waiting = run_held_long(&config, &flat_bars(15)?, &context)?;
        assert!(
            funding_of(&waiting)?.funding_entries().is_empty(),
            "{name}: nothing before the wait"
        );
        // Through 08:11: the grid instant is MISSING → fallback, paid, flagged.
        let after = run_held_long(&config, &flat_bars(16)?, &context)?;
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

#[test]
fn a_native_exit_before_the_rate_arrives_keeps_the_settlement_exposure_and_closed_totals()
-> Fallible<()> {
    use crypto_domain::campaign::ExitReason;
    use crypto_domain::shadow::{OrderIntent, OrderIntentBody};
    use crypto_runtime::kernel::state::PendingExit;
    let config = synthetic_config()?;
    let mut context = observed_context(true);
    context.funding[0].admitted_at = Ts(SETTLEMENT + 2 * MINUTE);
    let bars = flat_bars(8)?;
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(FIRST_OPEN),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &context,
        }],
        None,
    )?;
    let state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: QTY_E8,
            e_rt: 98.0,
            s_close: None,
            first_minute: FIRST_OPEN,
        },
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    for bar in &bars[..5] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let mut state = kernel.state().clone();
    let c = state.campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    let pin = c.pin.clone();
    let intent = OrderIntent::seal(OrderIntentBody {
        recipe: c.pin.entry_recipe.clone(),
        package: c.pin.package.clone(),
        campaign_id: CAMPAIGN,
        layer_id: LayerId(0),
        symbol: Symbol::BTC,
        side: Side::Long,
        qty: c.inventory(),
        reduce_only: true,
        approval_id: None,
        limit_policy: None,
        created_at: Ts(SETTLEMENT),
    })?;
    state.exits.push(PendingExit {
        intent,
        campaign_id: CAMPAIGN,
        symbol: Symbol::BTC,
        qty: Qty(QTY_E8),
        reason: Some(ExitReason::Emergency),
    });
    kernel.restore_state(state, *kernel.chain(), Some(Ts(SETTLEMENT)));
    let exit = bar_step(&bars[5])?;
    kernel.step(&exit.batch, &exit.payloads)?;
    let c = kernel.state().campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    assert_eq!(c.inventory(), Qty(0));
    assert_eq!(c.closed, Some(ExitReason::Emergency));
    assert!(c.ledger.funding_entries().is_empty());
    let realized = kernel.state().realized_closed;
    let fees = kernel.state().fees_closed;
    for bar in &bars[6..] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let c = kernel.state().campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    assert_eq!(c.pin, pin);
    assert_eq!(c.closed, Some(ExitReason::Emergency));
    assert_eq!(c.ledger.funding_entries().len(), 1);
    let entry = c.ledger.funding_entries()[0];
    assert_eq!(entry.notional, Money::notional(px(100.2), Qty(QTY_E8)));
    assert_eq!(kernel.state().funding_closed, entry.amount);
    assert_eq!(kernel.state().realized_closed, realized);
    assert_eq!(kernel.state().fees_closed, fees);
    c.ledger.validate_at_mark(px(100.2))?;
    Ok(())
}
