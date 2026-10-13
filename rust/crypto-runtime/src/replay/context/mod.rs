//! Context layer ① of the book step (PLAN I38-a "이미 있는 v3 부품 연결"): the lake's settled funding
//! (R4 `funding_1m`), 5m positioning snapshots (R12 `positioning_1m`) and 1m aggTrades rollups
//! (R9 `trades_1m`) → the book's FUNDING capability and `funding_per_interval` (SC-CORE `fund_rate`,
//! cost gate), the RF3 · RF4 · RF6 evidence records (`crypto_scenario::evidence`, STRATEGY §15 D-19)
//! and the zone-free microstructure items (`crypto_scenario::micro::evaluate_flow_evidence`, PLAN
//! I28 C60-01). Context never places an order: the evidence lists are records only (I14); funding
//! prices the cost gate exactly as the canon's FUNDING READY row does.
//!
//! **PIT (replay latency model `replay.pit.v1`).** Every lake row carries `available_at` = the
//! archive rule (`staging_job.v1` PUBLISH_LAG: `open_time + 1m + publish_lag_us`, evidence per
//! series in `crypto_etl.lake_context_rows`). A row is admitted at the first 1m barrier `B` with
//! `available_at ≤ B + step.barrier_timeout` ([`admit_at_barrier`], `crypto_data::barrier::
//! BarrierPolicy::INITIAL`, 3 s): the live barrier closes when its events arrived or at `B + 3 s`
//! (ARCHITECTURE §5-5), and the replay Tape already admits a 1m bar (publish lag 250 ms) at the
//! barrier of its close. So a trade minute (100 ms) and a settlement on the minute grid (3 s) are
//! admitted at their close, a positioning snapshot `T` (240 s + 60 s) at `T + 5m`. The admitted
//! barrier is the `available_at` handed to the scenario crate, whose own checks (`≤ decision_at`,
//! I1) then hold by construction. No lookahead: nothing admitted after `decision_at` is read.
//! Historical 1m bars use a borrowed pre-materialized book, so their original publications
//! must be revision zero within the close's barrier window. Both warmup and Tape reads reject
//! bars outside that model. Native resident arrival handling uses owned history and is separate.
//!
//! **Coverage.** Outside the collected spans of a series (the union of its applied job windows)
//! the capability is MISSING; inside, a missing settlement or snapshot shows as an old last row
//! (FUNDING STALE past `interval + funding_grace`, positioning dropped past `positioning_max_age`)
//! and a missing trade minute as the micro feature's own GAPPED / STALE (never a laundered 0, I13).
//!
//! **Liquidation map** ([`liquidation`], PLAN I38-b C90-17): map producer 7 read at every book step
//! into the per-symbol evidence feed (`LIQ_PRESSURE` item of a card's anchor zone); its inputs load
//! only when its switch is on.
//!
//! **Macro** ([`macro_ctx`], PLAN I38-c C90-18 · C90-19 · I38-f): the lake's macro calendar (D-30 windows → book
//! tag `EVENT_WINDOW`, campaign increase block, working increase orders cancelled), the US macro daily first
//! releases (regime → card evidence `MACRO_REGIME`) and the Kalshi `MARKET_IMPLIED` surprise (§18-0 2 → card
//! evidence `MACRO_SURPRISE`), loaded once per run, read PIT at every step.
//!
//! **Options + cross-venue** ([`options_ctx`], [`cross_venue_ctx`], PLAN I38-e C90-22): the lake's Deribit DVOL/GEX
//! artifacts (BTC/ETH only → card evidence `VOL_REGIME` · `OPTIONS_GAMMA`) and the Coinbase-vs-Binance premium
//! (→ card evidence `CROSS_VENUE`), loaded once per run, read PIT at every step.
//!
//! **Switches** ([`ContextSwitches`], ablation arms ⑳ ㉑ ㉒ ㉓ ㉔ ㉕ ㉖ ㉗ ㉘ ㉙ = one switch OFF each): default ON, the
//! canon rows these inputs feed — SC-CORE `fund_rate` reads funding when FUNDING is READY, the card
//! carries `supporting/conflicting_evidence[]` from the D-19 providers and C60-01 micro features —
//! and the M1 target mask (STRATEGY EVID-00 S-07) masks only BOOK, aggTrades receipt time and TEXT.
//! PLAN "컨텍스트 층 원칙": I33 keeps or drops each layer by the with/without comparison.
use crypto_data::barrier::BarrierPolicy;
use crypto_domain::num::{Dur, Rate, Ts, Vol};
use crypto_domain::time::Tf;
use crypto_scenario::micro::{AggIdRange, TapeMinute, TradeMinuteStats, TradeRollup1m};
use crypto_store::lake::{FundingRow, PositioningRow, TradeRow};
use serde::Serialize;

use crate::dump::{DumpError, LakeMonths};

mod axis_artifact;
pub mod cot_ctx;
pub mod cross_venue_ctx;
pub mod data_axes;
pub mod immutable_identity;
pub mod liquidation;
pub mod liquidity_ctx;
pub mod live_funding;
pub mod live_liquidation;
pub mod live_positioning;
pub mod live_trades;
pub mod macro_ctx;
pub mod oi_aggregate_ctx;
pub mod options_ctx;
#[cfg_attr(not(feature = "live"), expect(dead_code))] // Original context capture/restore is used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
pub(crate) mod original;
pub mod sentiment_ctx;
pub mod stats;
pub mod step;
pub mod text_ctx;

pub use cross_venue_ctx::{CrossVenueContext, EMPTY_CROSS_VENUE};
pub use immutable_identity::AuxContextSnapshotIdentity;
pub use liquidation::{LiqSeries, load_liq_series};
pub use macro_ctx::{EMPTY_MACRO, MacroContext};
pub use options_ctx::{EMPTY_OPTIONS, OptionsContext};
pub use step::{ContextReading, read_context, read_funding_cost, read_trade_state};
pub use text_ctx::{EMPTY_TEXT, TextContext};

/// Context switches (module docs "Switches"): each is one ablation arm's key. `liquidation`
/// default ON (PLAN I38-b): map producer 7 is a strength modifier (STRATEGY OBS-03 #7) recorded as a
/// card evidence item only — it creates no level and changes no card creation, gate or size
/// (evidence is never a size, score or probability, I14). `event_window` default ON (PLAN I38-c):
/// D-30 is canon core ("창 안 위험 증가 0"), not an optional layer. `macro_regime` default ON as a
/// record-only item (as `liquidation`; §21-2 context axis).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct ContextSwitches {
    /// `context.funding` (arm ⑳ OFF): settled funding → FUNDING READY and `funding_per_interval`.
    pub funding: bool,
    /// `context.providers` (arm ㉑ OFF): RF3 · RF4 · RF6 evidence records on the cards.
    pub providers: bool,
    /// `context.micro` (arm ㉒ OFF): trade-flow micro items (CVD · OFI · taker share) on the cards.
    pub micro: bool,
    /// `context.liquidation` (arm ㉓ OFF): the liquidation map's `LIQ_PRESSURE` item on the cards.
    pub liquidation: bool,
    /// `context.event_window` (arm ㉔ OFF): the D-30 scheduled-macro windows (STATE-05; canon core, so ON).
    pub event_window: bool,
    /// `context.macro_regime` (arm ㉕ OFF): the US macro regime's `MACRO_REGIME` item on the cards.
    pub macro_regime: bool,
    /// `context.macro_surprise` (arm ㉖ OFF): the CPI · core PCE · NFP · FOMC surprise's `MACRO_SURPRISE`
    /// item on the cards (PLAN I38-f).
    pub macro_surprise: bool,
    /// `context.text_layer` (arm ㉗ OFF, PLAN I38-d): the §19 TEXT classification outbox — the active
    /// classification's `EVENT_IMPACT` card evidence item and the FALLBACK alert record (no hold, D-41).
    pub text_layer: bool,
    /// `context.options` (arm ㉘ OFF, PLAN I38-e): Deribit DVOL/GEX — the `VOL_REGIME` and `OPTIONS_GAMMA`
    /// card evidence items (BTC/ETH only).
    pub options_context: bool,
    /// `context.cross_venue` (arm ㉙ OFF, PLAN I38-e): the Coinbase-vs-Binance premium — the `CROSS_VENUE`
    /// card evidence item.
    pub cross_venue_context: bool,
    /// I47 A8 contrarian sentiment, default OFF. Omitted when OFF to preserve base identity.
    #[serde(skip_serializing_if = "is_off")]
    pub sentiment: bool,
    /// I47 A5 stablecoin liquidity, default OFF (record only).
    #[serde(skip_serializing_if = "is_off")]
    pub liquidity: bool,
    /// I47 A7 CFTC BTC/ETH positioning, default OFF (record only).
    #[serde(skip_serializing_if = "is_off")]
    pub cot: bool,
    /// I47 B1/B2 cross-venue OI-weighted funding, default OFF (record only).
    #[serde(skip_serializing_if = "is_off")]
    pub oi_aggregate: bool,
}

fn is_off(on: &bool) -> bool {
    !*on
}

impl ContextSwitches {
    /// Established layers ON; I47 optional axes OFF (base replay identity unchanged).
    pub const V3_INITIAL: ContextSwitches = ContextSwitches {
        funding: true,
        providers: true,
        micro: true,
        liquidation: true,
        event_window: true,
        macro_regime: true,
        macro_surprise: true,
        text_layer: true,
        options_context: true,
        cross_venue_context: true,
        sentiment: false,
        liquidity: false,
        cot: false,
        oi_aggregate: false,
    };

    /// `true` when some switch reads the lake's context streams.
    pub fn is_any_on(&self) -> bool {
        self.funding || self.providers || self.micro || self.liquidation
    }

    /// `true` when the step hands the book an evidence feed.
    pub fn is_feed_on(&self) -> bool {
        self.providers
            || self.micro
            || self.liquidation
            || self.macro_regime
            || self.macro_surprise
            || self.text_layer
            || self.options_context
            || self.cross_venue_context
            || self.sentiment
            || self.liquidity
            || self.cot
            || self.oi_aggregate
    }
}

/// Context policy (not ablation keys); every value's source is on its field.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ContextPolicy {
    /// Native accepted sealed R9 rows per symbol; resource guard. `# unverified initial` 4096.
    pub live_trade_max_points: usize,
    /// Bounded native map input rows per symbol, resource guard. `# unverified initial` 65536.
    pub live_liquidation_max_points: usize,
    /// Native joined R12 identities per symbol; resource guard. `# unverified initial` 4096.
    pub live_positioning_max_points: usize,
    /// Bounded live settlement identities per symbol; resource guard, not a trading threshold.
    /// `# unverified initial` 4096. Settled history is retained by the existing warmup duration.
    pub live_funding_max_points: usize,
    /// Warm-up read before the window: the RF3 crowd baseline (288 × 5m = 24 h) plus a margin.
    /// `# unverified initial` 2 days.
    pub warmup: Dur,
    /// A settlement stays READY for its own interval plus this grace (a `calc_time` a few ms after
    /// the boundary is labelled one minute later, `funding_rate.v1`). `# unverified initial` 2 min.
    pub funding_grace: Dur,
    /// A positioning snapshot is read while `decision_at − snapshot ≤` this. `# unverified initial`
    /// 10 min = two 5m snapshots (Arm A's staleness gate lived in `strategies/requirements.py`,
    /// `crypto_scenario::evidence` module docs).
    pub positioning_max_age: Dur,
    /// RF3 crowd window: the newest snapshot and up to 287 earlier ones (Arm A
    /// `_DIVERGENCE_HISTORY_LIMIT` 288, `market_data/sources/binance_rest.py:184`).
    pub crowd_window: usize,
    /// RF3 flow bars (15m) of the taker delta window, the newest included (Arm A BAR_FLOW M15
    /// lookback = `CVD_DIVERGENCE` M horizon 50 bars, `market_data/indicators.py:719-726`).
    pub flow_bars: usize,
    /// Minimum baseline samples of a robust z (Arm A `_DIVERGENCE_MIN_SAMPLES` 20,
    /// `binance_rest.py:201`; `BAR_FLOW_MIN_SAMPLES` 20, `indicators.py:731`).
    pub z_min_samples: usize,
    /// v61 review #9: native OI snapshots kept for the D-65 entry score past the liquidation map's
    /// processed interval — the 4 h OI change plus its 15 min tolerance (`# unverified initial`,
    /// `kernel::campaign::entry::external` `change_window` · `oi_tolerance`).
    pub score_oi_window: Dur,
    /// v61 review #9: native kline minutes kept for the D-65 kline CVD — the 60 min window ending
    /// at the last 15m boundary, so at most 75 min back (`# unverified initial`).
    pub score_minute_window: Dur,
    /// v61 review #9: rows of that score window per symbol, resource guard (`# unverified
    /// initial` 512: ~51 OI snapshots at 5 min + 75 minutes, with room).
    pub score_tail_max_points: usize,
}

impl ContextPolicy {
    pub const INITIAL: ContextPolicy = ContextPolicy {
        live_trade_max_points: 4096,
        live_liquidation_max_points: 65536,
        live_positioning_max_points: 4096,
        live_funding_max_points: 4096,
        warmup: Dur(2 * Dur::DAY.0),
        funding_grace: Dur(2 * Dur::MINUTE.0),
        positioning_max_age: Dur(10 * Dur::MINUTE.0),
        crowd_window: 288,
        flow_bars: 50,
        z_min_samples: 20,
        score_oi_window: Dur(4 * Dur::HOUR.0 + 15 * Dur::MINUTE.0),
        score_minute_window: Dur(75 * Dur::MINUTE.0),
        score_tail_max_points: 512,
    };
}

/// One settlement as the book reads it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FundingPoint {
    pub funding_time: Ts,
    pub admitted_at: Ts,
    pub interval: Dur,
    /// Settled rate per `interval`, positive = longs pay.
    pub rate: Rate,
}

/// One positioning snapshot as the book reads it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PositioningPoint {
    pub snapshot_at: Ts,
    pub admitted_at: Ts,
    /// Global account long/short ratio (crowd).
    pub crowd: Rate,
    /// Top-trader position long/short ratio (smart money).
    pub top: Rate,
}

/// One symbol's context rows for a run (read once, PIT-cut at every step).
#[derive(Debug, Clone, Default)]
pub struct ContextSeries {
    /// 1m trade rollups; `available_at` = the admitted barrier.
    pub trades: Vec<TradeRollup1m>,
    pub trade_coverage: Vec<(Ts, Ts)>,
    pub funding: Vec<FundingPoint>,
    pub funding_coverage: Vec<(Ts, Ts)>,
    pub positioning: Vec<PositioningPoint>,
    pub positioning_coverage: Vec<(Ts, Ts)>,
    /// Map producer 7 inputs (`liquidation`); `None` = switch off or not loaded.
    pub liquidation: Option<LiqSeries>,
}

/// No context rows: synthetic kernels, runs without context streams.
pub static EMPTY_CONTEXT: ContextSeries = ContextSeries {
    trades: Vec::new(),
    trade_coverage: Vec::new(),
    funding: Vec::new(),
    funding_coverage: Vec::new(),
    positioning: Vec::new(),
    positioning_coverage: Vec::new(),
    liquidation: None,
};

/// The first 1m barrier that admits a row available at `available_at` (module docs "PIT").
pub fn admit_at_barrier(available_at: Ts, policy: &BarrierPolicy) -> Result<Ts, DumpError> {
    let latest = Ts(available_at.0 - policy.barrier_timeout.0);
    let open = Tf::M1.bar_open(latest)?;
    Ok(if open == latest {
        open
    } else {
        Tf::M1.bar_close(open)?
    })
}

fn spans(read: &[(i64, i64)]) -> Vec<(Ts, Ts)> {
    read.iter().map(|(a, b)| (Ts(*a), Ts(*b))).collect()
}

fn build_trade(row: &TradeRow, policy: &BarrierPolicy) -> Result<TradeRollup1m, DumpError> {
    let first = u64::try_from(row.first_agg_trade_id).unwrap_or(0);
    let last = u64::try_from(row.last_agg_trade_id).unwrap_or(0);
    Ok(TradeRollup1m {
        open_time: Ts(row.open_time_us),
        available_at: admit_at_barrier(Ts(row.available_at_us), policy)?,
        tape: TapeMinute::Complete(TradeMinuteStats {
            taker_buy: Vol(row.taker_buy_volume_e8),
            taker_sell: Vol(row.taker_sell_volume_e8),
            agg_ids: Some(AggIdRange { first, last }),
        }),
    })
}

impl ContextSeries {
    /// No context (a run without context streams, or every switch off).
    pub fn empty() -> ContextSeries {
        ContextSeries::default()
    }

    /// The context rows of `[t0, t1)` from the symbol's lake (module docs).
    pub fn load(lake: &LakeMonths<'_>, t0: i64, t1: i64) -> Result<ContextSeries, DumpError> {
        let barrier = BarrierPolicy::INITIAL;
        let (trade_rows, trade_read) = lake.read_collected_rows::<TradeRow>(t0, t1)?;
        let (funding_rows, funding_read) = lake.read_collected_rows::<FundingRow>(t0, t1)?;
        let (positioning_rows, positioning_read) =
            lake.read_collected_rows::<PositioningRow>(t0, t1)?;
        let mut series = ContextSeries {
            trade_coverage: spans(&trade_read),
            funding_coverage: spans(&funding_read),
            positioning_coverage: spans(&positioning_read),
            ..ContextSeries::default()
        };
        for row in &trade_rows {
            series.trades.push(build_trade(row, &barrier)?);
        }
        for row in &funding_rows {
            series.funding.push(FundingPoint {
                funding_time: Ts(row.funding_time_us),
                admitted_at: admit_at_barrier(Ts(row.available_at_us), &barrier)?,
                interval: Dur(i64::from(row.funding_interval_hours) * Dur::HOUR.0),
                rate: Rate(row.funding_rate_e8),
            });
        }
        for row in &positioning_rows {
            series.positioning.push(PositioningPoint {
                snapshot_at: Ts(row.open_time_us),
                admitted_at: admit_at_barrier(Ts(row.available_at_us), &barrier)?,
                crowd: Rate(row.global_long_short_ratio_e8),
                top: Rate(row.top_position_long_short_ratio_e8),
            });
        }
        Ok(series)
    }

    /// Row counts `(trades, funding, positioning)` (run reports).
    pub fn counts(&self) -> (usize, usize, usize) {
        (
            self.trades.len(),
            self.funding.len(),
            self.positioning.len(),
        )
    }
}

/// `at` lies inside one of `spans` (`[start, end]`: a step at the exclusive end still reads the
/// span's last rows).
pub(crate) fn is_covered(spans: &[(Ts, Ts)], at: Ts) -> bool {
    spans.iter().any(|(start, end)| *start < at && at <= *end)
}
