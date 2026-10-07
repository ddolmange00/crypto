//! The context of one book step at `decision_at` (`super` module docs): FUNDING capability and
//! `funding_per_interval`, the TRADE capability, the RF3 · RF4 · RF6 records for both card sides
//! and the zone-free micro lists.
//!
//! Decisions (canon silent), besides the module ones:
//! - **Funding per interval** = the last settled rate (the canon's `premiumIndex.lastFundingRate`
//!   is the live estimate; the archive holds settlements only, so the last settlement is the
//!   estimate `f_pay_est` of SC-CORE `fund_rate`), rescaled to the book's `card.funding_interval`
//!   (8 h) when the symbol settles on another interval (`rate × 8h / interval`, toward zero), so
//!   `fund_rate`'s `× H_exp / 8h` and the RF4 · RF6 per-interval bounds read one unit.
//! - **Micro feed time** = the admitted instant of the newest trade minute read; provenance
//!   `A_DIRECT` for every context input (venue archive values; their `available_at` follows the
//!   archive rule, module docs).
use crypto_domain::capability::{Capability, CapabilityMask, CapabilityState, MaskState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate, Ts};
use crypto_domain::symbol::Side;
use crypto_scenario::evidence::{
    CrowdPositioning, EvidenceContext, EvidenceInputs, EvidencePolicy, EvidenceProvider,
    EvidenceRecord, Reading, TakerFlow, evaluate_evidence,
};
use crypto_scenario::micro::{
    MicroEvidenceLists, MicroInputs, MicroPolicy, evaluate_flow_evidence, split_micro_evidence,
};

use super::live_funding::FundingView;
use super::live_positioning::PositioningView;
use super::live_trades::TradeView;
use super::stats::{compute_log_divergence, compute_robust_z, compute_taker_delta_z};
use super::{ContextPolicy, ContextSeries, ContextSwitches, is_covered};

/// Trade minutes handed to the micro features and the RF3 flow window (the 15m × 50 window plus
/// the current bar's minutes).
const TRADE_TAIL_MINUTES: usize = 15 * 51;

/// What one book step reads from the context.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct ContextReading {
    pub funding: Option<CapabilityState>,
    pub funding_per_interval: Option<Rate>,
    pub trade: Option<CapabilityState>,
    pub providers: Vec<EvidenceRecord>,
    /// Micro lists (both sides) and their feed time.
    pub micro: Option<(MicroEvidenceLists, Ts)>,
}

fn reading<T>(value: T, available_at: Ts) -> Reading<T> {
    Reading {
        value,
        available_at,
        provenance: Provenance::ADirect,
    }
}

/// FUNDING state and the per-8h rate at `at` (module docs).
fn read_funding(
    funding: FundingView<'_>,
    at: Ts,
    book_interval: Dur,
    policy: &ContextPolicy,
) -> (CapabilityState, Option<Reading<Rate>>) {
    let Some(point) = funding.latest(at) else {
        return (CapabilityState::Missing, None);
    };
    if !funding.is_covered(at) && !funding.has_native_rate(point, at) {
        return (CapabilityState::Missing, None);
    }
    if i128::from(at.0) - i128::from(point.funding_time.0)
        > i128::from(point.interval.0) + i128::from(policy.funding_grace.0)
    {
        return (CapabilityState::Stale, None);
    }
    let scaled = i128::from(point.rate.0) * i128::from(book_interval.0);
    let Some(rate) = i64::try_from(scaled / i128::from(point.interval.0.max(1))).ok() else {
        return (CapabilityState::Degraded, None);
    };
    (
        CapabilityState::Ready,
        Some(reading(Rate(rate), point.admitted_at)),
    )
}

/// RF3 crowd and RF6 long/short readings at `at` (fresh snapshot only).
fn read_positioning(
    positioning: PositioningView<'_>,
    at: Ts,
    policy: &ContextPolicy,
) -> (Option<Reading<CrowdPositioning>>, Option<Reading<Rate>>) {
    let visible = positioning.points(at, policy.crowd_window);
    let Some(last) = visible.last() else {
        return (None, None);
    };
    if (!positioning.is_covered(at) && !positioning.has_native_point(*last, at))
        || i128::from(at.0) - i128::from(last.snapshot_at.0)
            > i128::from(policy.positioning_max_age.0)
    {
        return (None, None);
    }
    let lsr = Some(reading(last.crowd, last.admitted_at));
    let window = &visible[visible.len().saturating_sub(policy.crowd_window)..];
    let baseline: Vec<f64> = window[..window.len() - 1]
        .iter()
        .filter_map(|p| compute_log_divergence(p.crowd, p.top))
        .collect();
    let crowd = compute_log_divergence(last.crowd, last.top)
        .and_then(|div| compute_robust_z(div, &baseline, policy.z_min_samples))
        .map(|z| {
            let value = CrowdPositioning {
                crowd_lsr: last.crowd,
                top_lsr: last.top,
                divergence_z_f64: z,
            };
            reading(value, last.admitted_at)
        });
    (crowd, lsr)
}

fn build_mask(funding: CapabilityState, trade: CapabilityState) -> CapabilityMask {
    let state = |s: CapabilityState| {
        if s == CapabilityState::Ready {
            MaskState::Ready
        } else {
            MaskState::Missing
        }
    };
    CapabilityMask {
        entries: [
            (Capability::Funding, state(funding)),
            (Capability::Trade, state(trade)),
        ]
        .into_iter()
        .collect(),
    }
}

fn evaluate_providers(
    inputs: &EvidenceInputs,
    mask: &CapabilityMask,
    at: Ts,
) -> Vec<EvidenceRecord> {
    let policy = EvidencePolicy::INITIAL;
    let mut records = Vec::with_capacity(6);
    for side in [Side::Long, Side::Short] {
        for provider in [
            EvidenceProvider::Rf3,
            EvidenceProvider::Rf4,
            EvidenceProvider::Rf6,
        ] {
            let context = EvidenceContext {
                card_side: side,
                decision_at: at,
                mask,
                inputs,
                policy: &policy,
            };
            records.push(evaluate_evidence(provider, &context));
        }
    }
    records
}

/// FUNDING state and the per-`book_interval` rate at `at` (cost inputs only: a trigger re-pricing
/// reads this at every barrier, the full [`read_context`] only at book steps).
pub fn read_funding_cost(
    series: &ContextSeries,
    switches: ContextSwitches,
    at: Ts,
    book_interval: Dur,
) -> (CapabilityState, Option<Rate>) {
    read_funding_cost_view(FundingView::seed(series), switches, at, book_interval)
}

pub(crate) fn read_funding_cost_view(
    funding: FundingView<'_>,
    switches: ContextSwitches,
    at: Ts,
    book_interval: Dur,
) -> (CapabilityState, Option<Rate>) {
    if !switches.funding {
        return (CapabilityState::Missing, None);
    }
    let (state, rate) = read_funding(funding, at, book_interval, &ContextPolicy::INITIAL);
    (state, rate.map(|r| r.value))
}

/// TRADE (aggTrades rollup) capability at `at`: READY inside the lake's `trades_1m` coverage.
pub fn read_trade_state(series: &ContextSeries, at: Ts) -> CapabilityState {
    if is_covered(&series.trade_coverage, at) {
        CapabilityState::Ready
    } else {
        CapabilityState::Missing
    }
}

/// The context of the book step at `at` (module docs); `book_interval` = `card.funding_interval`.
pub fn read_context(
    series: &ContextSeries,
    switches: ContextSwitches,
    at: Ts,
    book_interval: Dur,
) -> Result<ContextReading, String> {
    read_context_view(
        series,
        FundingView::seed(series),
        PositioningView::seed(series),
        switches,
        at,
        book_interval,
    )
}

pub(crate) fn read_context_view(
    series: &ContextSeries,
    funding: FundingView<'_>,
    positioning: PositioningView<'_>,
    switches: ContextSwitches,
    at: Ts,
    book_interval: Dur,
) -> Result<ContextReading, String> {
    read_context_views(
        series,
        funding,
        positioning,
        TradeView::seed(series),
        switches,
        at,
        book_interval,
    )
}

pub(crate) fn read_context_views(
    _series: &ContextSeries,
    funding: FundingView<'_>,
    positioning: PositioningView<'_>,
    trade: TradeView<'_>,
    switches: ContextSwitches,
    at: Ts,
    book_interval: Dur,
) -> Result<ContextReading, String> {
    let policy = ContextPolicy::INITIAL;
    let (funding_state, funding_rate) = if switches.funding {
        read_funding(funding, at, book_interval, &policy)
    } else {
        (CapabilityState::Missing, None)
    };
    let trade_state = trade.state(at);
    let trades = trade.points(at, TRADE_TAIL_MINUTES);
    let mut out = ContextReading {
        funding: switches.funding.then_some(funding_state),
        funding_per_interval: funding_rate.map(|r| r.value),
        trade: Some(trade_state),
        ..ContextReading::default()
    };
    if switches.providers {
        let (crowd, long_short_ratio) = read_positioning(positioning, at, &policy);
        let taker_flow = compute_taker_delta_z(&trades, at, policy.flow_bars, policy.z_min_samples)
            .map(|(z, admitted)| reading(TakerFlow { delta_z_f64: z }, admitted));
        let inputs = EvidenceInputs {
            crowd,
            taker_flow,
            funding_rate,
            long_short_ratio,
        };
        out.providers = evaluate_providers(&inputs, &build_mask(funding_state, trade_state), at);
    }
    if switches.micro && trade_state == CapabilityState::Ready {
        let inputs = MicroInputs {
            decision_at: at,
            trade: trade_state,
            book: CapabilityState::Missing,
            trades: &trades,
            books: &[],
        };
        let micro_policy = MicroPolicy::v3_initial();
        let mut items = Vec::with_capacity(6);
        for side in [Side::Long, Side::Short] {
            items.extend(
                evaluate_flow_evidence(&inputs, &micro_policy, side).map_err(|e| e.to_string())?,
            );
        }
        let fed_at = trades.last().map_or(at, |m| m.available_at);
        out.micro = Some((split_micro_evidence(&items), fed_at));
    }
    Ok(out)
}
