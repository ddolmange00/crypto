//! Bar SSOT: native 1m source → derived M5 … MO1 records with status, data revision and `late`,
//! and the series hash (STRATEGY §3 OBS-02 봉 SSOT; ARCHITECTURE.md §2 `Bar` · §3-3 R1/R2 · §3-10
//! 봉 SSOT · §5-5 · §5-6). No IO.
//!
//! Rules (each names its canon; trading meaning stays in STRATEGY, ARCHITECTURE.md §1-3):
//! - **Source and series.** Input = finalized native 1m bars of one `(venue, symbol)` (R1). M5 ·
//!   M15 · H1 · H4 · D1 · W1 re-aggregate them in memory and are never persisted (R2); MO1
//!   re-aggregates the month's D1 folds (OBS-02, §3-10 "MO1 = D1 재집계"). Grid, W1 Monday open and
//!   MO1 calendar come from [`Tf`] only. Every record carries the source venue/symbol with
//!   [`SeriesOrigin::Derived`](crypto_domain::bar::SeriesOrigin::Derived), so native and derived
//!   bars never share a series (OBS-02).
//! - **OHLCV** (§2 `Bar`): open of the first source bar, max high, min low, close of the last,
//!   volume sum (checked [`Vol`](crypto_domain::num::Vol)).
//! - **Coverage.** `present` = applied source minutes, `expected` = minutes of the whole interval.
//! - **Empty intervals** (§3-10 `empty_interval_semantics`; lake schema `bar_ohlcv.v1` row rules):
//!   a missing Binance USDⓈ-M minute is GAP (data missing), a missing Kraken minute is NO_TRADE.
//!   A bar is never synthesized (OBS-02 "1m 갭을 상위 TF 봉으로 몰래 메우지 않는다"). Under GAP, a
//!   grid interval that closes in `(previous boundary, B]`, does not start before the first applied
//!   minute and has no minute is still materialized: a [`DerivedInterval`] without a bar, GAPPED,
//!   `present = 0`, revision 0 (the OBS-05 L20 CAPABILITY_GAP input). Under NO_TRADE such an
//!   interval has no record.
//! - **Status** ([`BarStatus`]). PROVISIONAL while the interval is still open at the boundary:
//!   never finalized and never materialized (OBS-02 확정/잠정, T02). A closed interval is FINALIZED
//!   when complete (every minute present, or NO_TRADE), else GAPPED. *Conservative rule the canon
//!   does not state:* one GAP minute makes a closed bar GAPPED with `finalized = false`, so
//!   decisions never read it (OBS-02 "판단에는 확정봉만"; OBS-05 L20, OBS-07). `# unverified
//!   initial` for D1 · W1 · MO1: policy pending the Binance missing-minute measurement after the
//!   real ingest.
//! - **Revision** (OBS-02 "늦은 체결 정정은 봉 revision 사건"; §3-10 `BarRevised`). The derived
//!   `bar_source_revision` is data-determined: the sum over the present source minutes of
//!   (1 + their `bar_source_revision`); MO1 sums its D1 folds, which is the same sum over the
//!   month's minutes. The same minutes give the same revision whatever the call cadence or
//!   restart, and an inserted minute or a correction strictly increases it (overflow is an error).
//!   An interval whose inputs changed is emitted again as a new record flagged
//!   [`DerivedInterval::is_revision`], never edited in place.
//! - **late** (domain `Bar::late` "Applied at a later barrier than its own"; §5-5; STRATEGY OBS-05
//!   재기동 복구 and §9 EXEC-05 "정지 중 마감된 봉은 순서대로 처리 … LATE"): `late = close < B` for
//!   the boundary B the record is materialized at.
//! - **Order** (§5-5 Bar order): one materialization emits by close time, then `tf_rank` (MO1
//!   first … M5 last), then open time, so bars closed across several barriers come out in order.
//! - **Boundary and cold boot.** Every time input is the 1m barrier boundary B handed in by the
//!   caller (§5-3 decision_at, §5-5 barrier; no wall clock); B never goes back, for reads either.
//!   `restore_through(B)` rebuilds the state `materialize_through(B)` would leave, emitting
//!   nothing.
//! - **NO_TRADE premise.** An absent Kraken minute means "no trade" only if the caller offered
//!   every minute opening before B before handing in B. A NO_TRADE minute inserted into an
//!   interval already materialized FINALIZED is therefore refused; a correction (`Revised`) is
//!   allowed. Under GAP a minute arriving after its barrier is normal (T115).
//! - **Retention** (review F8, bounded memory; the caller calls
//!   [`BarAggregator::apply_retention`] after a materialization, a long replay after each one). A
//!   UTC day is *sealed* when its D1, W1 and MO1 intervals have closed by the last boundary and
//!   their latest records are FINALIZED and not pending again (then so is every interval inside
//!   the day). Sealing drops the day's minutes and the records of every interval that meets a sealed
//!   day (they can no longer change); emissions are unchanged. Every later offer (insert,
//!   correction or duplicate) whose M5 … MO1 intervals meet a sealed day is refused with
//!   [`BarError::Sealed`] — its dropped minutes can no longer be re-folded, and a silently wrong
//!   re-fold is worse than a refusal. A day is sealed once its week and month have closed (within
//!   ~5 weeks), so the working set stays at the open week and month plus every GAPPED stretch,
//!   which keeps its minutes so a late minute can still complete it (T115). Without the call
//!   nothing is dropped. The HOT ring (`BarRing`, §3-1) is a separate structure.
//! - **Intraday consumers.** `BarAggregator::new_intraday` owns only M5/M15, sharing these exact
//!   folds and correction rules. Its source closure is a completed, nonpending M15 interval:
//!   later offers into that explicitly sealed interval are refused. GAPPED M15 intervals retain
//!   their source for late repair. Old full-scope snapshots are restored exactly and restricted
//!   only by the consuming input owner; the full map/history path retains its v1 contract.
use crypto_domain::bar::{Bar, SeriesId};
use crypto_domain::error::ContractError;
use crypto_domain::num::{NumError, Ts};
use crypto_domain::symbol::Venue;
use crypto_domain::time::{Tf, TimeError};
use serde::{Deserialize, Serialize};

mod aggregate;
mod aggregator;
mod hash;

pub use aggregator::{
    BAR_AGGREGATOR_SNAPSHOT_VERSION, BarAggregator, BarAggregatorSnapshot, BarIntervalKey,
    DerivedIntervalSnapshot, MinuteApplied, SealedDayRange, WorkingSetSize,
};
pub use hash::{BAR_SERIES_HASH_TAG, compute_series_hash};

/// Derived timeframes (R2 = the §5-5 Bar order without 1m), highest first (`tf_rank` order).
pub const DERIVED_TFS: [Tf; 7] = [Tf::MO1, Tf::W1, Tf::D1, Tf::H4, Tf::H1, Tf::M15, Tf::M5];

/// Meaning of a source minute without a bar (§3-10 `empty_interval_semantics`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum EmptyIntervalSemantics {
    /// Data missing (Binance kline): a derived interval that lacks it is not complete.
    Gap,
    /// No trade in that minute (Kraken OHLCVT): nothing is missing.
    NoTrade,
}

impl EmptyIntervalSemantics {
    /// The venue's rule (§3-10: Kraken 1m 결측 = NO_TRADE, Binance kline 결측 = GAP).
    pub const fn for_venue(venue: Venue) -> EmptyIntervalSemantics {
        match venue {
            // Hyperliquid carries no bars here (R13 asset contexts only); a missing sample is a gap.
            Venue::BinanceUm | Venue::Hyperliquid => EmptyIntervalSemantics::Gap,
            Venue::Kraken => EmptyIntervalSemantics::NoTrade,
        }
    }
}

/// Source minutes behind a derived interval.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Coverage {
    /// Applied 1m bars inside the interval (up to the boundary for a provisional record).
    pub present: u32,
    /// Minutes of the whole interval.
    pub expected: u32,
}

impl Coverage {
    pub fn is_complete(self) -> bool {
        self.present == self.expected
    }
}

/// Lifecycle of a derived interval (see the module rules).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum BarStatus {
    /// Interval still open at the boundary; never finalized.
    Provisional,
    /// Interval closed with at least one GAP minute (without a bar when none arrived);
    /// `finalized = false`.
    Gapped,
    /// Interval closed and complete; the only status with `finalized = true`.
    Finalized,
}

/// One derived interval as materialized at a barrier boundary (or read as provisional): its bar,
/// or — only for a GAP interval that closed without any source minute — no bar. Built only by
/// this module: a bar has origin `Derived`, the record's `tf`/`open_time`/`late`, and
/// `finalized == (status == Finalized)`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DerivedInterval {
    series_id: SeriesId,
    tf: Tf,
    open_time: Ts,
    /// `close < boundary` of the materialization (= `bar.late`).
    late: bool,
    /// An earlier record of this interval is held (emitted or restored): a `BarRevised`.
    revises: bool,
    coverage: Coverage,
    status: BarStatus,
    bar: Option<Bar>,
}

impl DerivedInterval {
    pub fn series_id(&self) -> SeriesId {
        self.series_id
    }

    pub fn tf(&self) -> Tf {
        self.tf
    }

    pub fn open_time(&self) -> Ts {
        self.open_time
    }

    /// The derived bar; `None` only for a GAPPED interval without any source minute.
    pub fn bar(&self) -> Option<&Bar> {
        self.bar.as_ref()
    }

    pub fn coverage(&self) -> Coverage {
        self.coverage
    }

    pub fn status(&self) -> BarStatus {
        self.status
    }

    /// Materialized at a boundary after its close (domain `Bar::late`, §5-5).
    pub fn is_late(&self) -> bool {
        self.late
    }

    /// Supersedes an earlier record of the same interval (`BarRevised`, §3-10).
    pub fn is_revision(&self) -> bool {
        self.revises
    }

    /// Data revision of the bar (module rules); 0 without a bar.
    pub fn revision(&self) -> u32 {
        self.bar.as_ref().map_or(0, |bar| bar.bar_source_revision)
    }
}

/// Why a bar operation was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum BarError {
    #[error("seed-tail reconstruction refused: {reason}")]
    SeedTailReconstruction { reason: &'static str },
    #[error("invalid bar aggregator snapshot: {reason}")]
    InvalidSnapshot { reason: &'static str },
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error("{series_id:?} is not a native source series (R1)")]
    SourceNotNative { series_id: SeriesId },
    #[error("a record of {found:?} was offered to {expected:?}")]
    SeriesMismatch { expected: SeriesId, found: SeriesId },
    #[error("a {found:?} record was offered where {expected:?} is required")]
    TfMismatch { expected: Tf, found: Tf },
    #[error("source minute {open_time:?} is not finalized (R1 = confirmed bars only)")]
    SourceNotFinalized { open_time: Ts },
    #[error("{tf:?} is not a derived timeframe (R2 = 5m~MO1)")]
    NotDerivedTf { tf: Tf },
    #[error("minute {open_time:?}: revision {offered} is older than the applied revision {held}")]
    StaleRevision {
        open_time: Ts,
        held: u32,
        offered: u32,
    },
    #[error("minute {open_time:?}: revision {revision} was already applied with other values")]
    RevisionConflict { open_time: Ts, revision: u32 },
    #[error("NO_TRADE minute {open_time:?} changes FINALIZED {tf:?} interval {interval_open:?}")]
    NoTradeIntoFinalized {
        open_time: Ts,
        tf: Tf,
        interval_open: Ts,
    },
    #[error("boundary {offered:?} is before the previous boundary {previous:?}")]
    BoundaryRegressed { previous: Ts, offered: Ts },
    #[error("restore needs a fresh aggregator; it already reached boundary {previous:?}")]
    RestoreAfterBoundary { previous: Ts },
    #[error("{tf:?} interval {open_time:?} is pending without any source minute")]
    PendingWithoutSource { tf: Tf, open_time: Ts },
    #[error("series records are not strictly increasing at {open_time:?}")]
    SeriesNotIncreasing { open_time: Ts },
    #[error(
        "minute {open_time:?}: {tf:?} interval {interval_open:?} meets a day sealed by retention (its dropped minutes cannot be re-folded)"
    )]
    Sealed {
        open_time: Ts,
        tf: Tf,
        interval_open: Ts,
    },
}
