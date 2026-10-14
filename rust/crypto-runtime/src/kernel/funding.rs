//! Perp funding settlements of the held inventory (STRATEGY §9 ACCOUNT-01 `Wallet_t = Wallet_0 +
//! realized − fees + signed funding`; §12 PARAM-00 `cost.funding_fallback`; §21-3; PLAN I33 C90-02
//! "비용 후" account path). Runs before the minute fills of a step (`super` module docs, step 3):
//! every settlement instant of a symbol that became visible by the barrier is booked once on
//! every campaign exposed just before the settlement, including campaigns already closed when
//! the rate arrives, through `CampaignLedger::record_funding` — the one
//! accounting path, so the ledger identities hold (`crypto_campaign::accounting::identity`).
//!
//! Settlement instants and rates = the lake's `funding_1m` rows as the context layer read them
//! for the cost gates (`crate::replay::context::FundingPoint`, PLAN I38-a: one reader). PIT: a row
//! is booked at the first barrier `≥ admitted_at` (`available_at` rounded up to the minute
//! barrier), never before; its mark = the mark minute closing at `funding_time`
//! (`SymbolLane::read_mark_close_at`: S3 official when received, else S4 last-trade close — the
//! replay's `LAST_1M`, `super` module docs "Mark in replay").
//!
//! Payment = `qty × mark × rate` on the inventory just before settlement, long pays when `rate > 0`, short
//! receives (mirrored; the ledger rounds paid amounts up and received amounts down, §5-2).
//!
//! Fallback (canon): where the symbol's funding is MISSING for a settlement — the switch off (arm
//! ⑳), no coverage, or no row for an 8h grid instant (00/08/16 UTC, `cost.funding_interval`) by
//! `FALLBACK_WAIT` (11 min, two fundingRate polls; M-7) after it — `cost.funding_fallback` (0.01 %
//! per interval) is booked as paid by either side (`FundingBasis::FallbackAssumed`, counted in the
//! account lines). No other value.
//!
//! Decisions (canon silent):
//! - **Due rule**: per symbol the last booked instant is kept in the decision state
//!   (`DecisionState::funding_settled`, genesis = the run's `genesis_at`); an instant is due only
//!   if it lies more than `funding_grace` after it — a `calc_time` a few ms past the boundary and
//!   the boundary itself are one settlement, and an observed row admitted after the fallback
//!   already booked its grid instant is not booked a second time (the fallback stands).
//! - **Settlement exposure**: the ledger's bounded economic inventory history is queried strictly
//!   before the settlement instant, preserving funding-before-same-close-fill ordering. A rate
//!   admitted after a campaign closes still books that historical exposure; closed totals receive
//!   only the new funding delta. Late inventory changes reuse covered first selections and append
//!   full-amount differences; unavailable historical intervals create an explicit hold.
//! - **First selection**: FundingSettled records the immutable rate and complete selected quote
//!   through the common P1 ledger, including zero exposure and an explicit absent mark. Campaign
//!   postings retain the original pin/exposure and link to that source. Only the latest source
//!   per symbol is exposed as latest; correction history is bounded by the protection backlog.
pub mod correction;
mod history;
pub mod release;
use crypto_domain::funding::{FundingBasis, FundingSource, FundingSourceFields};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Money, Rate, Ts};
pub use history::{FundingHistory, FundingHistorySnapshot, FundingSymbolHistorySnapshot};

use super::payload::{FUNDING_SETTLED_SCHEMA, FundingPosting, FundingSettledPayload};
use super::state::{CampaignState, DecisionState};
use super::symbol::SymbolLane;
use super::{KernelConfig, KernelError, StepWork};
use crate::replay::context::ContextPolicy;

fn funding_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(format!("funding: {}", detail.to_string()))
}

/// One settlement to book: its instant and the observed rate (`None` = fallback).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct DueSettlement {
    at: Ts,
    rate: Option<Rate>,
    rate_available_at: Option<Ts>,
    rate_interval: Dur,
}

/// M-7 (2026-10-14 pre-shadow review): the fallback waits this long after a grid instant before it
/// books — two fundingRate polls (every 5 min at +30 s, `live::policy` `five_minute_offset`) and a
/// minute — so one late or missed poll is not settled at the 0.01 % fallback (`# unverified
/// initial` 11 min). Before, it waited `funding_grace` (2 min) and the late observation was then
/// ignored. `funding_grace` keeps its own role: one settlement within it of the last.
const FALLBACK_WAIT: Dur = Dur(11 * Dur::MINUTE.0);

/// Books every settlement due at `at` for every lane (module docs).
pub(super) fn apply_funding_settlements(
    state: &mut DecisionState,
    lanes: &[SymbolLane<'_>],
    config: &KernelConfig,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let grace = ContextPolicy::INITIAL.funding_grace;
    for lane in lanes {
        let symbol = lane.symbol();
        let last = state
            .funding_settled
            .get(&symbol)
            .copied()
            .unwrap_or(config.genesis_at);
        for due in collect_due(lane, config, at, last, (grace, FALLBACK_WAIT)) {
            let source = FundingSource::seal(FundingSourceFields {
                source_id: Digest32([0; 32]),
                run_key: config.run_key,
                symbol,
                settlement_at: due.at,
                decided_at: at,
                rate: due
                    .rate
                    .unwrap_or(config.policies.scenario.funding_fallback),
                basis: if due.rate.is_some() {
                    FundingBasis::Observed
                } else {
                    FundingBasis::FallbackAssumed
                },
                rate_available_at: due.rate_available_at,
                rate_interval: due.rate_interval,
                mark: lane.read_funding_mark_at(due.at),
            })
            .map_err(funding_error)?;
            let postings = book_settlement(state, &source)?;
            work.push(
                crypto_domain::transition::DurableTransitionKind::FundingSettled,
                at,
                &FundingSettledPayload {
                    schema: FUNDING_SETTLED_SCHEMA.to_string(),
                    source: source.clone(),
                    postings,
                },
            )?;
            let previous = state
                .funding_settled
                .get(&symbol)
                .copied()
                .unwrap_or(config.genesis_at);
            state.funding_history.record(&source, previous)?;
            state.funding_sources.insert(symbol, source);
            state.funding_settled.insert(symbol, due.at);
        }
    }
    Ok(())
}

/// The settlements of `lane` due at `at` in instant order (module docs "Due rule").
fn collect_due(
    lane: &SymbolLane<'_>,
    config: &KernelConfig,
    at: Ts,
    last: Ts,
    (grace, fallback_wait): (Dur, Dur),
) -> Vec<DueSettlement> {
    let is_due = |instant: Ts, last: Ts| instant.0 > last.0 + grace.0;
    let mut due = Vec::new();
    let mut last = last;
    if config.policies.context.funding {
        let mut points: Vec<_> = lane
            .driver
            .live_funding
            .view(lane.context())
            .points_after(last, at)
            .filter(|point| is_due(point.funding_time, last))
            .collect();
        points.sort_by_key(|point| point.funding_time);
        for point in points {
            if !is_due(point.funding_time, last) {
                continue;
            }
            due.push(DueSettlement {
                at: point.funding_time,
                rate: Some(point.rate),
                rate_available_at: Some(point.admitted_at),
                rate_interval: point.interval,
            });
            last = point.funding_time;
        }
    }
    let interval = config.policies.scenario.funding_interval.0.max(1);
    let mut grid = Ts((last.0 / interval + 1) * interval);
    while grid.0 + fallback_wait.0 <= at.0 {
        let observed = due
            .iter()
            .any(|d| !is_due(grid, d.at) && !is_due(d.at, grid));
        if !observed && is_due(grid, last) {
            due.push(DueSettlement {
                at: grid,
                rate: None,
                rate_available_at: None,
                rate_interval: config.policies.scenario.funding_interval,
            });
            last = grid;
        }
        grid = Ts(grid.0 + interval);
    }
    due.sort_by_key(|d| d.at);
    due
}

/// All symbols prepare their native additions before any mutable owner is replaced.
pub(super) fn apply_observations(
    lanes: &mut [SymbolLane<'_>],
    inputs: &super::event::StepInputs,
    at: Ts,
) -> Result<(), KernelError> {
    if inputs
        .funding
        .iter()
        .map(|event| &event.envelope)
        .chain(inputs.positioning.iter().map(|event| &event.envelope))
        .chain(inputs.liquidation.iter().map(|event| &event.envelope))
        .chain(inputs.trade_minutes.iter().map(|event| &event.envelope))
        .any(|event| !lanes.iter().any(|lane| event.symbol == Some(lane.symbol())))
    {
        return Err(KernelError::Batch(
            "funding symbol has no native owner".into(),
        ));
    }
    let prepared = lanes
        .iter()
        .enumerate()
        .map(|(index, lane)| {
            lane.driver
                .live_funding
                .prepare(&inputs.funding, lane.context(), lane.symbol(), at)
                .and_then(|funding| {
                    lane.driver
                        .live_positioning
                        .prepare(&inputs.positioning, lane.context(), lane.symbol(), at)
                        .and_then(|positioning| {
                            lane.driver
                                .live_liquidation
                                .prepare(
                                    &inputs.liquidation,
                                    &inputs.positioning,
                                    lane.symbol(),
                                    at,
                                    lane.driver.liquidation_cursor(),
                                )
                                .and_then(|liquidation| {
                                    if let Some(tail) = &liquidation {
                                        lane.driver
                                            .validate_liquidation_inputs(&tail.inputs())
                                            .map_err(|e| e.to_string())?;
                                    }
                                    let trades = lane.driver.live_trades.prepare(
                                        &inputs.trade_minutes,
                                        lane.context(),
                                        lane.symbol(),
                                        at,
                                    )?;
                                    Ok((index, funding, positioning, liquidation, trades))
                                })
                        })
                })
                .map_err(KernelError::Batch)
        })
        .collect::<Result<Vec<_>, _>>()?;
    for (index, funding, positioning, liquidation, trades) in prepared {
        if let Some(tail) = funding {
            lanes[index].driver.live_funding = tail;
        }
        if let Some(tail) = positioning {
            lanes[index].driver.live_positioning = tail;
        }
        if let Some(tail) = liquidation {
            lanes[index].driver.live_liquidation = tail;
        }
        if let Some(tail) = trades {
            lanes[index].driver.live_trades = tail;
        }
    }
    Ok(())
}

pub(super) fn retain_observations(lanes: &mut [SymbolLane<'_>], state: &DecisionState, at: Ts) {
    for lane in lanes {
        if let Some(&selected) = state.funding_settled.get(&lane.symbol()) {
            lane.driver
                .live_funding
                .retain_after_settlement(selected, at);
        }
    }
}

/// Books the selected source on every campaign exposed just before settlement.
fn book_settlement(
    state: &mut DecisionState,
    source: &FundingSource,
) -> Result<Vec<FundingPosting>, KernelError> {
    let holders = state
        .campaigns
        .values()
        .filter(|c| c.symbol == source.symbol && !state.funding_holds.contains_key(&c.campaign_id))
        .map(|c| {
            Ok((
                c.campaign_id,
                c.ledger
                    .inventory_before(source.settlement_at)
                    .map_err(funding_error)?,
            ))
        })
        .collect::<Result<Vec<_>, KernelError>>()?
        .into_iter()
        .filter_map(|(id, qty)| (qty.0 > 0).then_some(id))
        .collect::<Vec<_>>();
    let mut postings = Vec::new();
    if !holders.is_empty() && source.mark.is_none() {
        return Err(funding_error(format!(
            "{}: no mark at {}",
            source.symbol, source.settlement_at.0
        )));
    }
    for campaign_id in holders {
        let campaign = state
            .campaigns
            .get_mut(&campaign_id)
            .ok_or_else(|| funding_error("selected holder vanished"))?;
        let (posting, closed_delta) = book_campaign_funding(campaign, source)?;
        state.funding_closed = state
            .funding_closed
            .checked_add(closed_delta)
            .map_err(funding_error)?;
        postings.push(posting);
    }
    Ok(postings)
}

fn book_campaign_funding(
    campaign: &mut CampaignState,
    source: &FundingSource,
) -> Result<(FundingPosting, Money), KernelError> {
    let entry = campaign
        .ledger
        .record_funding_source(source)
        .map_err(funding_error)?
        .ok_or_else(|| funding_error("selected holder lost settlement exposure"))?;
    // Paid funding joins MGMT-07 costs; received funding never credits that budget.
    campaign
        .budget
        .reconcile_funding_cost(source.source_id, entry.amount)
        .map_err(funding_error)?;
    let closed_delta = if campaign.closed.is_some() {
        entry.amount
    } else {
        Money(0)
    };
    Ok((
        FundingPosting {
            campaign_id: campaign.campaign_id,
            pin: campaign.pin.clone(),
            side: campaign.side,
            inventory_e8: entry.inventory.0,
            notional_e16: entry.notional.0.to_string(),
            amount_e16: entry.amount.0.to_string(),
        },
        closed_delta,
    ))
}

/// The oldest still-needed economic boundary, from existing protection/funding policies. This
/// folds memory only, once per step; append-only trade evidence stays in the runtime ledger.
pub(super) fn retain_inventory_histories(
    state: &mut DecisionState,
    config: &KernelConfig,
    at: Ts,
) -> Result<(), KernelError> {
    // Reuse the existing bounded historical-protection horizon for both sides of reconciliation.
    // No new tuning number and no per-tick persistent snapshot.
    let horizon = Dur(i64::from(config.policies.protection.max_backlog_minutes) * Dur::MINUTE.0);
    let correction_floor = at
        .checked_sub(horizon)
        .map_err(funding_error)?
        .max(config.genesis_at);
    state.funding_history.retain_from(correction_floor);
    for campaign in state.campaigns.values_mut() {
        let funding = state
            .funding_settled
            .get(&campaign.symbol)
            .copied()
            .unwrap_or(config.genesis_at);
        let protection = campaign
            .protection_book
            .as_ref()
            .filter(|_| campaign.is_open() || campaign.inventory().0 > 0)
            .map(|book| book.earliest_unsettled_minute().checked_add(Dur::MINUTE))
            .transpose()
            .map_err(funding_error)?;
        let floor = protection
            .map_or(funding, |at| funding.min(at))
            .min(correction_floor);
        campaign
            .ledger
            .retain_inventory_from(floor)
            .map_err(funding_error)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const HOUR: i64 = 3_600_000_000;
    const MINUTE: i64 = 60_000_000;

    #[test]
    fn grace_makes_a_boundary_and_its_late_calc_time_one_settlement() {
        let grace = ContextPolicy::INITIAL.funding_grace;
        let is_due = |instant: i64, last: i64| instant > last + grace.0;
        assert!(!is_due(8 * HOUR + 5_000, 8 * HOUR));
        assert!(!is_due(8 * HOUR, 8 * HOUR + 5_000));
        assert!(is_due(16 * HOUR, 8 * HOUR + 5_000));
        assert!(!is_due(8 * HOUR + MINUTE, 8 * HOUR));
    }
}
