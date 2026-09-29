//! Perp funding settlements of the held inventory (STRATEGY §9 ACCOUNT-01 `Wallet_t = Wallet_0 +
//! realized − fees + signed funding`; §12 PARAM-00 `cost.funding_fallback`; §21-3; PLAN I33 C90-02
//! "비용 후" account path). Runs before the minute fills of a step (`super` module docs, step 3):
//! every settlement instant of a symbol that became visible by the barrier is booked once on
//! every open campaign holding inventory through `CampaignLedger::record_funding` — the one
//! accounting path, so the ledger identities hold (`crypto_campaign::accounting::identity`).
//!
//! Settlement instants and rates = the lake's `funding_1m` rows as the context layer read them
//! for the cost gates (`crate::replay::context::FundingPoint`, PLAN I38-a: one reader). PIT: a row
//! is booked at the first barrier `≥ admitted_at` (`available_at` rounded up to the minute
//! barrier), never before; its mark = the mark minute closing at `funding_time`
//! (`SymbolLane::read_mark_close_at`: S3 official when received, else S4 last-trade close — the
//! replay's `LAST_1M`, `super` module docs "Mark in replay").
//!
//! Payment = `qty × mark × rate` on the inventory at booking, long pays when `rate > 0`, short
//! receives (mirrored; the ledger rounds paid amounts up and received amounts down, §5-2).
//!
//! Fallback (canon): where the symbol's funding is MISSING for a settlement — the switch off (arm
//! ⑳), no coverage, or no row for an 8h grid instant (00/08/16 UTC, `cost.funding_interval`) by
//! `funding_grace` after it — `cost.funding_fallback` (0.01 % per interval) is booked as paid by
//! either side (`FundingBasis::FallbackAssumed`, counted in the account lines). No other value.
//!
//! Decisions (canon silent):
//! - **Due rule**: per symbol the last booked instant is kept in the decision state
//!   (`DecisionState::funding_settled`, genesis = the run's `genesis_at`); an instant is due only
//!   if it lies more than `funding_grace` after it — a `calc_time` a few ms past the boundary and
//!   the boundary itself are one settlement, and an observed row admitted after the fallback
//!   already booked its grid instant is not booked a second time (the fallback stands).
//! - **Inventory at booking**: the ledger keeps no inventory history, so a settlement is applied
//!   to the inventory as it stands when its row is admitted (observed: the barrier after the
//!   instant; fallback: `funding_grace` after it), before that step's fills.
//! - **No durable transition**: `crypto_domain::transition::DurableTransitionKind` has no funding
//!   kind; the settlement enters the state (and so every later decision, the checkpoint summary
//!   and the closing campaign's `funding_e16`) and recovery re-executes it (`crate::recovery`).
//!   A `FundingSettled` kind is a domain contract change (reported, not made here).
use crypto_campaign::accounting::FundingSettlement;
use crypto_domain::num::{Dur, Rate, Ts};
use crypto_domain::symbol::Symbol;

use super::state::DecisionState;
use super::symbol::SymbolLane;
use super::{KernelConfig, KernelError};
use crate::replay::context::ContextPolicy;

fn funding_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(format!("funding: {}", detail.to_string()))
}

/// One settlement to book: its instant and the observed rate (`None` = fallback).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct DueSettlement {
    at: Ts,
    rate: Option<Rate>,
}

/// Books every settlement due at `at` for every lane (module docs).
pub(super) fn apply_funding_settlements(
    state: &mut DecisionState,
    lanes: &[SymbolLane<'_>],
    config: &KernelConfig,
    at: Ts,
) -> Result<(), KernelError> {
    let grace = ContextPolicy::INITIAL.funding_grace;
    for lane in lanes {
        let symbol = lane.symbol();
        let last = state
            .funding_settled
            .get(&symbol)
            .copied()
            .unwrap_or(config.genesis_at);
        for due in collect_due(lane, config, at, last, grace) {
            book_settlement(state, lane, config, symbol, due)?;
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
    grace: Dur,
) -> Vec<DueSettlement> {
    let is_due = |instant: Ts, last: Ts| instant.0 > last.0 + grace.0;
    let mut due = Vec::new();
    let mut last = last;
    if config.policies.context.funding {
        for point in &lane.context().funding {
            if point.admitted_at > at || !is_due(point.funding_time, last) {
                continue;
            }
            due.push(DueSettlement {
                at: point.funding_time,
                rate: Some(point.rate),
            });
            last = point.funding_time;
        }
    }
    let interval = config.policies.scenario.funding_interval.0.max(1);
    let mut grid = Ts((last.0 / interval + 1) * interval);
    while grid.0 + grace.0 <= at.0 {
        let observed = due
            .iter()
            .any(|d| !is_due(grid, d.at) && !is_due(d.at, grid));
        if !observed && is_due(grid, last) {
            due.push(DueSettlement {
                at: grid,
                rate: None,
            });
            last = grid;
        }
        grid = Ts(grid.0 + interval);
    }
    due.sort_by_key(|d| d.at);
    due
}

/// Books `due` on every open campaign of `symbol` with inventory.
fn book_settlement(
    state: &mut DecisionState,
    lane: &SymbolLane<'_>,
    config: &KernelConfig,
    symbol: Symbol,
    due: DueSettlement,
) -> Result<(), KernelError> {
    let fallback = config.policies.scenario.funding_fallback;
    let holders: Vec<_> = state
        .campaigns
        .values()
        .filter(|c| c.symbol == symbol && c.is_open() && c.inventory().0 > 0)
        .map(|c| c.campaign_id)
        .collect();
    if holders.is_empty() {
        return Ok(());
    }
    let mark = lane
        .read_mark_close_at(due.at)
        .ok_or_else(|| funding_error(format!("{symbol}: no mark at {}", due.at.0)))?;
    let settlement = FundingSettlement {
        at: due.at,
        mark,
        rate: due.rate,
    };
    for campaign_id in holders {
        if let Some(campaign) = state.campaigns.get_mut(&campaign_id) {
            let entry = campaign
                .ledger
                .record_funding(settlement, fallback)
                .map_err(funding_error)?;
            // Paid funding joins the campaign's cost budget (MGMT-07 κ "누적 펀딩+수수료"; received
            // funding is not credited, `checkpoint` module docs).
            if let Some(entry) = entry.filter(|entry| entry.amount.0 > 0) {
                campaign
                    .budget
                    .record_cost(entry.amount)
                    .map_err(funding_error)?;
            }
        }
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
