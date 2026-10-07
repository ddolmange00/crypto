//! Context rows of the recorder (PLAN I38-b C90-16): the live twins of the lake rows the replay
//! reads, so live and replay read identical rows.
//!
//! - `openInterestHist` 5m → `open_interest_hist_1m` (R12), one row per new snapshot.
//! - `globalLongShortAccountRatio` + `topLongShortPositionRatio` 5m → `positioning_1m` (R12): the two
//!   snapshots of one instant are joined (the archive row holds both); a half that finds no partner
//!   within `PAIR_TIMEOUT` is dropped and counted (`positioning_unpaired`), never emitted half-empty.
//! - `fundingRate` → `funding_1m` (R4): a settlement with its interval (the gap to the previous
//!   settlement of the same response), labelled like the archive (`open_time = floor_minute(funding_time
//!   − 1 µs)`, the 1m bar closing at or after the settlement).
//! - Hyperliquid `metaAndAssetCtxs` → `hl_asset_ctx_1m` (R13): the last sample of each minute
//!   (`super::samples::LastSampleBuilder`, the R5 / R6 rule).
//!
//! `available_at` of a live row = its receipt, but never before its minute's close (the lake row rule
//! "available_at ≥ open_time + interval_us", `crypto_store::lake::staged_rows`): a 5m snapshot
//! labelled `T` and received at `T + 30 s` is usable from `T + 1m` — later than the receipt, never
//! earlier. Rows older than the last emitted one of their (symbol, stream) are dropped (the REST
//! pages overlap by design: `limit` covers more than one poll interval).
mod snapshot;
pub use snapshot::{ContextRollupsSnapshot, PendingPairSnapshot};

use std::collections::BTreeMap;

use crypto_domain::num::{Dur, Rate, Ts, Vol};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_domain::time::Tf;
use crypto_store::lake::{
    FundingRow, HlAssetCtxRow, LakeRow, LakeStream, OpenInterestHistRow, PositioningRow,
};

use super::samples::{ClosedSample, LastSampleBuilder};
use crate::live::census::CensusSource;
use crate::live::endpoint::RestEndpoint;
use crate::live::error::LiveError;
use crate::live::hyperliquid::HlAssetCtx;
use crate::live::normalize::MarketPayload;

/// A ratio half waits this long for its partner. `# unverified initial` 15 min = three 5m polls
/// (the REST `limit` of 3 re-serves a late half on the next two polls).
const PAIR_TIMEOUT: Dur = Dur(15 * Dur::MINUTE.0);

/// One context row for the sink.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ContextRow {
    OpenInterestHist(Symbol, OpenInterestHistRow),
    Positioning(Symbol, PositioningRow),
    Funding(Symbol, FundingRow),
    HlAssetCtx(Symbol, HlAssetCtxRow),
}

impl ContextRow {
    /// Counter label of the row's stream.
    pub fn label(&self) -> &'static str {
        match self {
            Self::OpenInterestHist(..) => "open_interest_hist_1m",
            Self::Positioning(..) => "positioning_1m",
            Self::Funding(..) => "funding_1m",
            Self::HlAssetCtx(..) => "hl_asset_ctx_1m",
        }
    }
}

#[derive(Debug, Clone, Copy, Default)]
struct PendingPair {
    global: Option<(Rate, Ts)>,
    top: Option<(Rate, Ts)>,
    first_seen: Option<Ts>,
}

/// Dequeue-side state of the context rollups.
#[derive(Debug, Clone, Default)]
pub struct ContextRollups {
    last_oi: BTreeMap<Symbol, Ts>,
    last_positioning: BTreeMap<Symbol, Ts>,
    last_funding: BTreeMap<Symbol, Ts>,
    pending: BTreeMap<(Symbol, Ts), PendingPair>,
    hl: BTreeMap<Symbol, LastSampleBuilder<HlAssetCtx>>,
    /// Ratio halves dropped without a partner.
    pub positioning_unpaired: u64,
}

/// Lent only by the original native owner before a matching public poll advances its cursor.
/// An empty cursor authenticates no previous output; it does not attest source coverage.
pub(in crate::live::recorder) struct NativeContextBoundary {
    symbol: Symbol,
    stream: LakeStream,
    first_unemitted: Option<Ts>,
}

impl NativeContextBoundary {
    pub(in crate::live::recorder) fn permits<R: LakeRow>(&self, symbol: Symbol, row: &R) -> bool {
        self.symbol == symbol
            && self.stream == R::STREAM
            && self
                .first_unemitted
                .is_none_or(|floor| row.open_time_us() >= floor.0)
    }
}

fn available(open_time: Ts, received_at: Ts) -> Result<Ts, LiveError> {
    Ok(received_at.max(open_time.checked_add(Dur::MINUTE)?))
}

fn checked<R: LakeRow>(row: R) -> Result<R, LiveError> {
    row.validate_values()
        .map_err(|(rule, detail)| LiveError::RollupRow {
            detail: format!("{rule:?}: {detail}"),
        })?;
    Ok(row)
}

fn is_new(last: &mut BTreeMap<Symbol, Ts>, symbol: Symbol, at: Ts) -> bool {
    let fresh = last.get(&symbol).is_none_or(|seen| at > *seen);
    if fresh {
        last.insert(symbol, at);
    }
    fresh
}

impl ContextRollups {
    pub(super) fn read_publication_boundary(
        &self,
        endpoint: RestEndpoint,
        symbol: Symbol,
    ) -> Result<Option<NativeContextBoundary>, LiveError> {
        let (stream, cursor, funding) = match endpoint {
            RestEndpoint::OpenInterestHist5m => (
                LakeStream::OpenInterestHist1m,
                self.last_oi.get(&symbol),
                false,
            ),
            RestEndpoint::GlobalLongShortAccountRatio5m
            | RestEndpoint::TopLongShortPositionRatio5m => (
                LakeStream::Positioning1m,
                self.last_positioning.get(&symbol),
                false,
            ),
            RestEndpoint::FundingRate => {
                (LakeStream::Funding1m, self.last_funding.get(&symbol), true)
            }
            _ => return Ok(None),
        };
        let first_unemitted = cursor
            .map(|cursor| {
                let label = if funding {
                    Tf::M1.bar_open(cursor.checked_sub(Dur(1))?)?
                } else {
                    *cursor
                };
                Ok::<Ts, LiveError>(label.checked_add(Dur::MINUTE)?)
            })
            .transpose()?;
        Ok(Some(NativeContextBoundary {
            symbol,
            stream,
            first_unemitted,
        }))
    }

    /// Reuse the existing join and preserve the later original partner receipt for native input.
    pub(super) fn apply_observed(
        &mut self,
        symbol: Symbol,
        source: CensusSource,
        payload: &MarketPayload,
        received_at: Ts,
    ) -> Result<(Vec<ContextRow>, Ts), LiveError> {
        let joined_receipt = match payload {
            MarketPayload::LongShortRatio { at, .. } => self
                .pending
                .get(&(symbol, *at))
                .map(|pair| {
                    pair.global
                        .into_iter()
                        .chain(pair.top)
                        .fold(received_at, |at, (_, receipt)| at.max(receipt))
                })
                .unwrap_or(received_at),
            _ => received_at,
        };
        Ok((
            self.apply(symbol, source, payload, received_at)?,
            joined_receipt,
        ))
    }

    /// Interrupts only open Hyperliquid samples. Completed-row cursors and original ratio
    /// halves remain intact; every builder is checked before replacing the native HL map.
    pub fn interrupt_open_samples(&mut self, at: Ts) -> Result<(), LiveError> {
        let mut hl = self.hl.clone();
        for symbol in CORE_SYMBOLS {
            hl.entry(symbol).or_default();
        }
        for builder in hl.values_mut() {
            builder.interrupt_open(at)?;
        }
        self.hl = hl;
        Ok(())
    }

    /// The rows a decoded context frame completes (module docs).
    pub fn apply(
        &mut self,
        symbol: Symbol,
        source: CensusSource,
        payload: &MarketPayload,
        received_at: Ts,
    ) -> Result<Vec<ContextRow>, LiveError> {
        match (payload, source) {
            (MarketPayload::OpenInterestHist { at, open_interest }, _) => {
                self.apply_oi(symbol, *at, *open_interest, received_at)
            }
            (MarketPayload::LongShortRatio { at, ratio }, CensusSource::Rest(endpoint)) => {
                let is_top = endpoint == RestEndpoint::TopLongShortPositionRatio5m;
                self.apply_ratio(symbol, *at, (*ratio, is_top), received_at)
            }
            (
                MarketPayload::FundingSettlement {
                    funding_time,
                    rate,
                    interval_hours: Some(hours),
                },
                _,
            ) => self.apply_funding(symbol, *funding_time, (*rate, *hours), received_at),
            (MarketPayload::HlAssetCtx(ctx), _) => self.apply_hl(symbol, *ctx, received_at),
            _ => Ok(Vec::new()),
        }
    }

    fn apply_oi(
        &mut self,
        symbol: Symbol,
        at: Ts,
        open_interest: Vol,
        received_at: Ts,
    ) -> Result<Vec<ContextRow>, LiveError> {
        if !is_new(&mut self.last_oi, symbol, at) {
            return Ok(Vec::new());
        }
        let row = checked(OpenInterestHistRow {
            open_time_us: at.0,
            revision: 0,
            available_at_us: available(at, received_at)?.0,
            sum_open_interest_e8: open_interest.0,
        })?;
        Ok(vec![ContextRow::OpenInterestHist(symbol, row)])
    }

    fn apply_ratio(
        &mut self,
        symbol: Symbol,
        at: Ts,
        (ratio, is_top): (Rate, bool),
        received_at: Ts,
    ) -> Result<Vec<ContextRow>, LiveError> {
        self.drop_stale_pairs(received_at);
        if self
            .last_positioning
            .get(&symbol)
            .is_some_and(|seen| at <= *seen)
        {
            return Ok(Vec::new());
        }
        let pair = self.pending.entry((symbol, at)).or_default();
        pair.first_seen.get_or_insert(received_at);
        let slot = if is_top {
            &mut pair.top
        } else {
            &mut pair.global
        };
        slot.get_or_insert((ratio, received_at));
        let (Some((global, g_at)), Some((top, t_at))) = (pair.global, pair.top) else {
            return Ok(Vec::new());
        };
        self.pending.remove(&(symbol, at));
        self.last_positioning.insert(symbol, at);
        let row = checked(PositioningRow {
            open_time_us: at.0,
            revision: 0,
            available_at_us: available(at, g_at.max(t_at))?.0,
            global_long_short_ratio_e8: global.0,
            top_position_long_short_ratio_e8: top.0,
        })?;
        Ok(vec![ContextRow::Positioning(symbol, row)])
    }

    fn drop_stale_pairs(&mut self, now: Ts) {
        let before = self.pending.len();
        self.pending.retain(|_, pair| {
            pair.first_seen
                .is_none_or(|seen| now.0.saturating_sub(seen.0) <= PAIR_TIMEOUT.0)
        });
        self.positioning_unpaired += (before - self.pending.len()) as u64;
    }

    fn apply_funding(
        &mut self,
        symbol: Symbol,
        funding_time: Ts,
        (rate, hours): (Rate, i32),
        received_at: Ts,
    ) -> Result<Vec<ContextRow>, LiveError> {
        if !is_new(&mut self.last_funding, symbol, funding_time) {
            return Ok(Vec::new());
        }
        let open_time = Tf::M1.bar_open(Ts(funding_time.0 - 1))?;
        let row = checked(FundingRow {
            open_time_us: open_time.0,
            revision: 0,
            available_at_us: available(open_time, received_at)?.0,
            funding_time_us: funding_time.0,
            funding_interval_hours: hours,
            funding_rate_e8: rate.0,
        })?;
        Ok(vec![ContextRow::Funding(symbol, row)])
    }

    fn apply_hl(
        &mut self,
        symbol: Symbol,
        ctx: HlAssetCtx,
        received_at: Ts,
    ) -> Result<Vec<ContextRow>, LiveError> {
        let builder = self.hl.entry(symbol).or_default();
        match builder.record_sample(received_at, ctx, received_at)? {
            Some(closed) => Ok(vec![build_hl_row(symbol, &closed)?]),
            None => Ok(Vec::new()),
        }
    }

    /// Hyperliquid minutes released at close + `grace` (time-driven, like R5 / R6).
    pub fn close_due(&mut self, now: Ts, grace: Dur) -> Result<Vec<ContextRow>, LiveError> {
        let mut out = Vec::new();
        for (symbol, builder) in &mut self.hl {
            if let Some(closed) = builder.close_due(now, grace)? {
                out.push(build_hl_row(*symbol, &closed)?);
            }
        }
        self.drop_stale_pairs(now);
        Ok(out)
    }
}

fn build_hl_row(
    symbol: Symbol,
    closed: &ClosedSample<HlAssetCtx>,
) -> Result<ContextRow, LiveError> {
    let row = checked(HlAssetCtxRow {
        open_time_us: closed.open_time.0,
        revision: 0,
        available_at_us: closed.available_at.0,
        sample_time_us: closed.sample_time.0,
        open_interest_e8: closed.sample.open_interest.0,
        max_leverage: i32::try_from(closed.sample.max_leverage).unwrap_or(i32::MAX),
    })?;
    Ok(ContextRow::HlAssetCtx(symbol, row))
}
