//! 1m rollups the features read: R10 book → [`BookRollup1m`] through [`OfiRollupBuilder`] (OFI =
//! 1m rollup, raw 0), and the R9 aggTrades rollup record [`TradeRollup1m`] (ARCHITECTURE §3-3).
//!
//! OFI of one coherent revision against the previous one is the level-1 order-flow imbalance of
//! Cont · Kukanov · Stoikov (2014, STRATEGY §23 [#47-48]):
//! `e = 1{b ≥ b'}·q_b − 1{b ≤ b'}·q_b' − 1{a ≤ a'}·q_a + 1{a ≥ a'}·q_a'` (primes = previous
//! revision), summed over the minute in base quantity e8 (exact i128).
use crypto_domain::num::{Dur, Px, Qty, Ts, Vol};
use crypto_domain::time::Tf;

use super::{MicroError, input_error};

/// Top of book plus the displayed top-20 quantity of each side (R7 snapshot depth) at one coherent
/// revision.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BookTop {
    pub bid: Px,
    pub bid_qty: Qty,
    pub ask: Px,
    pub ask_qty: Qty,
    pub bid_depth: Qty,
    pub ask_depth: Qty,
}

impl BookTop {
    fn validate(&self) -> Result<(), MicroError> {
        if self.bid.0 <= 0 || self.bid >= self.ask {
            return Err(input_error("book top is 0 < bid < ask (not crossed)"));
        }
        if self.bid_qty.0 <= 0 || self.ask_qty.0 <= 0 {
            return Err(input_error("best bid and ask quantities are positive"));
        }
        if self.bid_depth < self.bid_qty || self.ask_depth < self.ask_qty {
            return Err(input_error("top-20 depth includes the best level"));
        }
        Ok(())
    }
}

/// A snapshot re-bases the book; a diff chains onto the previous revision (`pu = last u`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum RevisionKind {
    Snapshot,
    Diff,
}

/// One revision of the synchronized in-memory book (R10 → memory book; Binance `u` / `pu`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BookRevision {
    pub kind: RevisionKind,
    /// Final update id `u`.
    pub update_id: u64,
    /// Previous final update id `pu` (ignored for a snapshot).
    pub previous_update_id: u64,
    /// Source event time: the minute bucket.
    pub event_time: Ts,
    pub available_at: Ts,
    pub top: BookTop,
}

/// A minute during which the book was coherent from start to end; every price and depth is the
/// minute's last coherent revision.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BookMinuteStats {
    /// Σ OFI over the minute's chained diffs, base quantity e8.
    pub ofi_e8: i128,
    pub revisions: u32,
    pub last_update_id: u64,
    pub close: BookTop,
    /// Lowest best bid and highest best ask the minute showed (its opening top included).
    pub bid_low: Px,
    pub ask_high: Px,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BookMinute {
    Coherent(BookMinuteStats),
    /// A sequence gap, an out-of-order revision or a re-base happened inside the minute.
    Gapped,
    /// No coherent book during the whole minute.
    Recovering,
}

/// Sealed 1m book rollup (R10 "OFI 롤업 영구").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BookRollup1m {
    pub open_time: Ts,
    pub available_at: Ts,
    pub minute: BookMinute,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Base {
    update_id: u64,
    top: BookTop,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct OpenMinute {
    open_time: Ts,
    coherent_at_open: bool,
    gapped: bool,
    ofi_e8: i128,
    revisions: u32,
    bid_low: Option<Px>,
    ask_high: Option<Px>,
}

/// Book revisions → sealed 1m rollups. State = the last coherent revision and one open minute; no
/// revision is kept or returned (raw 0).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct OfiRollupBuilder {
    base: Option<Base>,
    minute: Option<OpenMinute>,
}

/// OFI contribution of `next` against `previous` (module doc formula).
pub fn compute_ofi_increment(previous: &BookTop, next: &BookTop) -> i128 {
    let q = |qty: Qty| i128::from(qty.0);
    let mut e = 0i128;
    if next.bid >= previous.bid {
        e += q(next.bid_qty);
    }
    if next.bid <= previous.bid {
        e -= q(previous.bid_qty);
    }
    if next.ask <= previous.ask {
        e -= q(next.ask_qty);
    }
    if next.ask >= previous.ask {
        e += q(previous.ask_qty);
    }
    e
}

impl OfiRollupBuilder {
    /// Applies one revision; returns the minutes it sealed (a revision in a later minute seals
    /// every earlier one), never a per-revision record.
    pub fn apply_revision(
        &mut self,
        revision: &BookRevision,
    ) -> Result<Vec<BookRollup1m>, MicroError> {
        revision.top.validate()?;
        if revision.available_at < revision.event_time {
            return Err(input_error("available_at >= source event time"));
        }
        let open_time = Tf::M1.bar_open(revision.event_time)?;
        let mut sealed = Vec::new();
        match self.minute.map(|minute| minute.open_time) {
            None => self.minute = Some(self.open_minute(open_time)),
            Some(current) if open_time > current => {
                sealed = self.seal_before(open_time, revision.available_at)?;
            }
            Some(current) if open_time < current => {
                self.record_gap();
                return Ok(sealed);
            }
            Some(_) => {}
        }
        self.record_revision(revision)?;
        Ok(sealed)
    }

    /// Seals every minute that closed at or before `barrier` (the runtime's 1m barrier); minutes
    /// without revisions are sealed too (coherent = unchanged book, zero OFI).
    pub fn seal_through(&mut self, barrier: Ts) -> Result<Vec<BookRollup1m>, MicroError> {
        let end = Tf::M1.bar_open(barrier)?;
        self.seal_before(end, barrier)
    }

    fn open_minute(&self, open_time: Ts) -> OpenMinute {
        OpenMinute {
            open_time,
            coherent_at_open: self.base.is_some(),
            gapped: false,
            ofi_e8: 0,
            revisions: 0,
            bid_low: self.base.map(|base| base.top.bid),
            ask_high: self.base.map(|base| base.top.ask),
        }
    }

    fn seal_before(&mut self, end: Ts, sealed_at: Ts) -> Result<Vec<BookRollup1m>, MicroError> {
        let mut sealed = Vec::new();
        while let Some(minute) = self.minute {
            if minute.open_time >= end {
                break;
            }
            let close = minute.open_time.checked_add(Dur::MINUTE)?;
            sealed.push(BookRollup1m {
                open_time: minute.open_time,
                available_at: close.max(sealed_at),
                minute: self.close_minute(&minute),
            });
            self.minute = Some(self.open_minute(close));
        }
        Ok(sealed)
    }

    fn close_minute(&self, minute: &OpenMinute) -> BookMinute {
        match (minute.gapped, minute.coherent_at_open, self.base) {
            (true, _, _) => BookMinute::Gapped,
            (false, true, Some(base)) => BookMinute::Coherent(BookMinuteStats {
                ofi_e8: minute.ofi_e8,
                revisions: minute.revisions,
                last_update_id: base.update_id,
                close: base.top,
                bid_low: minute.bid_low.unwrap_or(base.top.bid),
                ask_high: minute.ask_high.unwrap_or(base.top.ask),
            }),
            (false, _, _) => BookMinute::Recovering,
        }
    }

    /// Sequence gap or out-of-order revision: diffs stop chaining until a snapshot (T03).
    fn record_gap(&mut self) {
        self.base = None;
        if let Some(minute) = self.minute.as_mut() {
            minute.gapped = true;
        }
    }

    fn record_revision(&mut self, revision: &BookRevision) -> Result<(), MicroError> {
        let next = Base {
            update_id: revision.update_id,
            top: revision.top,
        };
        match (revision.kind, self.base) {
            (RevisionKind::Snapshot, _) => {
                self.base = Some(next);
                if let Some(minute) = self.minute.as_mut() {
                    minute.gapped = true;
                }
            }
            (RevisionKind::Diff, None) => {}
            // Already applied (Arm A `orderbook.py:178-179`).
            (RevisionKind::Diff, Some(base)) if revision.update_id <= base.update_id => {}
            (RevisionKind::Diff, Some(base)) if revision.previous_update_id != base.update_id => {
                self.record_gap();
            }
            (RevisionKind::Diff, Some(base)) => {
                let increment = compute_ofi_increment(&base.top, &revision.top);
                if let Some(minute) = self.minute.as_mut() {
                    minute.ofi_e8 = minute
                        .ofi_e8
                        .checked_add(increment)
                        .ok_or(input_error("minute OFI fits i128"))?;
                    minute.revisions = minute.revisions.saturating_add(1);
                    minute.bid_low = Some(
                        minute
                            .bid_low
                            .map_or(next.top.bid, |low| low.min(next.top.bid)),
                    );
                    minute.ask_high = Some(
                        minute
                            .ask_high
                            .map_or(next.top.ask, |high| high.max(next.top.ask)),
                    );
                }
                self.base = Some(next);
            }
        }
        Ok(())
    }
}

/// First and last aggTrade id of a minute (ids are contiguous: count = last − first + 1).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AggIdRange {
    pub first: u64,
    pub last: u64,
}

/// Taker volumes of one minute, base e8.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TradeMinuteStats {
    pub taker_buy: Vol,
    pub taker_sell: Vol,
    /// `None` = no trade in the minute (both volumes 0).
    pub agg_ids: Option<AggIdRange>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TapeMinute {
    Complete(TradeMinuteStats),
    /// The aggTrades tape of the minute has a hole (Arm A `execution/queue_model.py:258-262`).
    Gapped,
}

/// 1m aggTrades rollup (R9 "1m 롤업(taker buy/sell·count·CVD)"); CVD is derived from consecutive
/// minutes, the count from the id range.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TradeRollup1m {
    pub open_time: Ts,
    pub available_at: Ts,
    pub tape: TapeMinute,
}

impl TradeMinuteStats {
    pub(super) fn validate(&self) -> Result<(), MicroError> {
        if self.taker_buy.0 < 0 || self.taker_sell.0 < 0 {
            return Err(input_error("taker volumes are not negative"));
        }
        let traded = self.taker_buy.0 != 0 || self.taker_sell.0 != 0;
        match self.agg_ids {
            Some(range) if range.first > range.last => {
                Err(input_error("aggTrade id range is first <= last"))
            }
            Some(_) if !traded => Err(input_error("a minute with trades has volume")),
            None if traded => Err(input_error("volume comes with an aggTrade id range")),
            _ => Ok(()),
        }
    }
}
