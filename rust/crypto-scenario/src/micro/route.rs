//! SCOUT routing under capability gaps (SC-CORE 「창·결손에서의 진입」 1m · BOOK · 15m/5m rows; OBS-07;
//! EXEC-00 체결 3-arm; S-16 · T42 · T136).
use std::collections::BTreeSet;

use crypto_domain::capability::CapabilityState;
use crypto_domain::shadow::FillArm;
use crypto_domain::time::Tf;

use crate::intent::BestQuote;
use crate::tags::SymbolCapabilities;
use crate::trigger::FeedStatus;

/// Which trigger events a SCOUT may use.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum ScoutTiming {
    /// 5m R(bar) / RECLAIM ∨ 1m SWEEP_RECLAIM / SWEEP_RETURN; RB/SX `departure_ok` on 1m bars.
    OneMinuteAndFiveMinute,
    /// 1m MISSING: 5m events only; RB/SX `departure_ok` on 5m bars (tagged degraded).
    FiveMinuteOnly,
    /// 15m or 5m not READY: no SCOUT, the card starts at CONFIRMATION.
    ConfirmationFirst,
}

/// How a stage limit is priced (EXEC-00; BOOK row).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum StagePricing {
    /// Long `min(best_bid, cap, p*)`, short `max(best_ask, floor, p*_short)`.
    PegToBest,
    /// BOOK MISSING: long `min(cap, p*)`, short `max(floor, p*_short)` — no peg.
    FixedEdge,
}

/// Inputs the trigger feed, the entry intent and the shadow fill model take for one symbol.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ScoutRoute {
    pub scout: ScoutTiming,
    /// Status of `TriggerFeed::m1` / `m5` / `m15` (a capability that is not READY reads MISSING).
    pub m1: FeedStatus,
    pub m5: FeedStatus,
    pub m15: FeedStatus,
    pub pricing: StagePricing,
    /// TOB and trade-through always; the queue arm only while BOOK and aggTrades are READY.
    pub fill_arms: BTreeSet<FillArm>,
}

fn feed_status(caps: &SymbolCapabilities, tf: Tf) -> FeedStatus {
    if caps.is_bar_ready(tf) {
        FeedStatus::Ready
    } else {
        FeedStatus::Missing
    }
}

/// The route of a symbol with `caps` and the `TRADE` (aggTrades) state `trade`. Only READY counts
/// as ready (`tags` module decision).
pub fn evaluate_scout_route(caps: &SymbolCapabilities, trade: CapabilityState) -> ScoutRoute {
    let (m1, m5, m15) = (
        feed_status(caps, Tf::M1),
        feed_status(caps, Tf::M5),
        feed_status(caps, Tf::M15),
    );
    let scout = if m5 != FeedStatus::Ready || m15 != FeedStatus::Ready {
        ScoutTiming::ConfirmationFirst
    } else if m1 != FeedStatus::Ready {
        ScoutTiming::FiveMinuteOnly
    } else {
        ScoutTiming::OneMinuteAndFiveMinute
    };
    let book_ready = caps.is_book_ready();
    let mut fill_arms = BTreeSet::from([FillArm::Tob, FillArm::TradeThrough]);
    if book_ready && trade == CapabilityState::Ready {
        fill_arms.insert(FillArm::Queue);
    }
    ScoutRoute {
        scout,
        m1,
        m5,
        m15,
        pricing: if book_ready {
            StagePricing::PegToBest
        } else {
            StagePricing::FixedEdge
        },
        fill_arms,
    }
}

impl ScoutRoute {
    /// The quote an `IntentRequest` carries: `None` under [`StagePricing::FixedEdge`], so a stale
    /// or recovering book never pegs a stage.
    pub fn stage_quote(&self, quote: Option<BestQuote>) -> Option<BestQuote> {
        match self.pricing {
            StagePricing::PegToBest => quote,
            StagePricing::FixedEdge => None,
        }
    }
}
