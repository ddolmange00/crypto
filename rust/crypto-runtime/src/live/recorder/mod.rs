//! Public recorder and shared-kernel loop adapter (PLAN I34; ARCHITECTURE §3-2, §3-7, §5-5).
//!
//! What it does when started: two routed WebSocket connections over the five core symbols
//! (/public: bookTicker, depth@100ms; /market: markPrice@1s, kline_1m, aggTrade), REST pollers for klines,
//! markPriceKlines, premiumIndex, aggTrades, openInterest, the `/futures/data` 5m snapshots and
//! fundingRate, the read-only Hyperliquid info poller (PLAN I38-b), the capability census with
//! hysteresis, and 1m rollups (R1 bars, R3 mark, R9 trade minutes, R5 open interest and R6
//! premium samples). Public depth also drives bounded in-memory snapshot/diff reconstruction.
//! It persists no raw bookTicker or L2 frame. [`run::execute_decision_recorder`] shares this
//! receive loop with a caller-bootstrapped [`session::DecisionSession`], persisting exact cuts
//! through the same Tape owner before applying the kernel. The `record --run` CLI remains
//! capture-only until resident identity, seed and recovery bootstrap are connected.
//! A WS kind
//! silent on every symbol for the silence window is dropped from the next subscription (REST stays
//! its source).
//!
//! Output ([`sink::StoreRollupSink`]): consumed frames → Tape write-ahead (row h,
//! `crypto_store::tape`), rollup rows → live capture staging jobs per (symbol, stream, UTC hour)
//! (row g, `crypto_store::lake::write_live_staging_job`), which `crypto-runtime lake ingest`
//! applies to the lake (row f). No Arrow and no store layout in this crate.
//!
//! **Not wired (reported):** the capability-transition ledger rows (row a,
//! `crypto_store::ledger`) — the recorder counts durable transitions; the automatic ingest of
//! staged jobs (a maintenance/CLI step); the Tape seal (§4-2).
//!
//! Start mode: `crypto-runtime record --run --for <d> --report <p>` ([`start`]: sink from the
//! storage policy, watermark guard, stop on duration / `<report>.stop` / Ctrl-C, bytes/day report
//! [`report`]). Starting the recorder needs 대표님 approval (OWN-L); `--dry-run` prints the plan.
pub mod checkpoint;
pub mod context;
pub mod core;
pub mod decision;
pub mod decision_sink;
pub mod inputs;
pub mod projection;
pub mod report;
pub mod resident;
pub mod run;
pub mod samples;
pub mod session;
pub mod sink;
pub mod start;
pub mod tape;

use std::collections::BTreeSet;
use std::fmt::Write as _;

use crypto_domain::num::Dur;
use crypto_domain::symbol::CORE_SYMBOLS;
use crypto_store::retention::StoragePolicy;

use super::endpoint::{PublicWsSubscription, RestEndpoint, WsRoute, WsStreamKind};
use super::error::LiveError;
use super::policy::LivePolicy;

/// Recorder numbers.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecorderPolicy {
    /// An official S3 mark row replaces the sampled row of its minute when it arrives within
    /// close + this window. `# unverified initial` 60 s = STRATEGY EXEC-01 §5 "마감 +60초 안에 S3".
    pub mark_official_window: Dur,
    /// A rollup minute without a later frame is released at close + this grace. `# unverified
    /// initial` 60 s: canon silent; the same window as `mark_official_window`, so every rollup of
    /// minute m is final by m + 2 min (the recorder has no latency budget, only completeness).
    pub rollup_close_grace: Dur,
}

impl RecorderPolicy {
    pub fn initial() -> RecorderPolicy {
        RecorderPolicy {
            mark_official_window: Dur::MINUTE,
            rollup_close_grace: Dur::MINUTE,
        }
    }
}

/// Binance USDⓈ-M REQUEST_WEIGHT limit per minute (`exchangeInfo.rateLimits`, public docs
/// "General Info · Limits"). Printed for comparison only; the recorder does not read it live.
pub const PUBLISHED_WEIGHT_PER_MINUTE: u32 = 2400;
/// 1m rows per UTC day per symbol.
const MINUTES_PER_DAY: u64 = 1440;

/// Store rows the recorder writes through (lake f), stages in (g) and writes ahead to (Tape h).
const STORE_ROWS: [&str; 3] = ["f", "g", "h"];

/// Builds the dry-run plan text: endpoints, streams, request weight, rollups, storage budget,
/// retention, watermark rule, blockers and the approval needed. Reads nothing but `storage`.
pub fn build_recorder_plan_report(
    live: &LivePolicy,
    recorder: &RecorderPolicy,
    storage: &StoragePolicy,
) -> Result<String, LiveError> {
    live.validate()?;
    let mut out = String::new();
    let _ = writeln!(
        out,
        "recorder dry-run: no connection is opened, nothing is written"
    );
    write_stream_lines(&mut out, live)?;
    write_rollup_lines(&mut out, recorder);
    write_storage_lines(&mut out, storage)?;
    let _ = writeln!(
        out,
        "bytes/day: unknown until the 24 h run measures it (C80-11 replaces the B_v3 assumptions)"
    );
    let _ = writeln!(
        out,
        "not wired: ledger capability rows (row a), automatic lake ingest of staged jobs, Tape seal"
    );
    let _ = writeln!(
        out,
        "approval: starting the recorder = `record --run --for <d> --report <p>` (OWN-L, 대표님)"
    );
    Ok(out)
}

fn write_stream_lines(out: &mut String, live: &LivePolicy) -> Result<(), LiveError> {
    for route in WsRoute::ALL {
        let pairs: BTreeSet<_> = CORE_SYMBOLS
            .iter()
            .flat_map(|symbol| {
                WsStreamKind::ALL
                    .into_iter()
                    .filter(|kind| kind.route() == route)
                    .map(move |kind| (*symbol, kind))
            })
            .collect();
        let subscription = PublicWsSubscription::combined(pairs)?;
        let _ = writeln!(out, "ws connect: {}", subscription.url());
    }
    let silence = live.census.silence_floor.0 / Dur::SECOND.0;
    let _ = writeln!(
        out,
        "ws drop rule: a kind silent on all 5 symbols for >= {silence} s leaves its routed subscription; delivery state is measured after connecting"
    );
    let mut total = 0u32;
    for endpoint in RestEndpoint::PERIODIC {
        let Some(every) = live.poll_every(endpoint) else {
            continue;
        };
        let per_min = u32::try_from(Dur::MINUTE.0 / every.0.max(1))
            .unwrap_or(u32::MAX)
            .max(1);
        let weight = per_min.saturating_mul(5).saturating_mul(endpoint.weight());
        total = total.saturating_add(weight);
        let _ = writeln!(
            out,
            "rest GET {}: every {} ms x 5 symbols, weight {} each, {weight} weight/min",
            endpoint.path(),
            every.0 / Dur::MILLISECOND.0,
            endpoint.weight(),
        );
    }
    let extra_pages = u32::from(live.rest_poll.agg_trades_max_pages.saturating_sub(1));
    let _ = writeln!(
        out,
        "rest GET {}: on-demand snapshot/resync only, limit 1000, weight {} each; at most one outstanding per CORE5 symbol, shared cooldown",
        RestEndpoint::DepthSnapshot.path(),
        RestEndpoint::DepthSnapshot.weight(),
    );
    let _ = writeln!(
        out,
        "rest weight/min: {total} base (aggTrades catch-up pages up to +{extra_pages} per poll), published limit {PUBLISHED_WEIGHT_PER_MINUTE}"
    );
    Ok(())
}

fn write_rollup_lines(out: &mut String, recorder: &RecorderPolicy) {
    let rows = MINUTES_PER_DAY * 5;
    let window = recorder.mark_official_window.0 / Dur::SECOND.0;
    let _ = writeln!(
        out,
        "rollup R1 bars_1m (REST klines): {rows} rows/day -> lake row f (schema bar_ohlcv.v1)"
    );
    let _ = writeln!(
        out,
        "rollup R3 mark_1m (S3 official within {window} s else S1/S2 sampled): {rows} rows/day -> lake row f (schema mark_ohlc.v1)"
    );
    let _ = writeln!(
        out,
        "rollup R9 trades_1m (REST aggTrades): {rows} rows/day -> lake row f (schema agg_trade_flow.v1)"
    );
    let _ = writeln!(
        out,
        "rollup R5 open_interest_1m (REST openInterest, last sample per minute): {rows} rows/day -> lake row f (schema open_interest.v1)"
    );
    let _ = writeln!(
        out,
        "rollup R6 premium_1m (premiumIndex / markPrice, last sample per minute): {rows} rows/day -> lake row f (schema premium_index.v1)"
    );
    let _ = writeln!(
        out,
        "staging: one live capture job per (symbol, stream, UTC hour) -> lake row g, applied by `crypto-runtime lake ingest`"
    );
    let _ = writeln!(
        out,
        "tape write-ahead: REST klines, mark samples, mark klines, open interest -> row h (fsync per append)"
    );
    let _ = writeln!(
        out,
        "not persisted: bookTicker R8 and depth R10 raw (N7), R7 top-20 snapshots, raw aggTrades (R9 raw = event slices only)"
    );
    let _ = writeln!(
        out,
        "context R12 open_interest_hist_1m (REST openInterestHist 5m) + positioning_1m (globalLongShortAccountRatio + topLongShortPositionRatio 5m, joined per snapshot): {} rows/day each -> lake row f (schemas open_interest_hist.v1, positioning.v1)",
        5 * 288
    );
    let _ = writeln!(
        out,
        "context R4 funding_1m (REST fundingRate, settled, labelled like the archive) -> lake row f (schema funding_rate.v1)"
    );
    let _ = writeln!(
        out,
        "context R13 hl_asset_ctx_1m (read-only POST {} metaAndAssetCtxs, weight 20/min of 1200): {rows} rows/day -> lake row f venue hyperliquid (schema hl_asset_ctx.v1)",
        crate::live::hyperliquid::HL_INFO_URL
    );
}

fn write_storage_lines(out: &mut String, storage: &StoragePolicy) -> Result<(), LiveError> {
    for id in STORE_ROWS {
        let row = storage
            .stores
            .iter()
            .find(|row| row.id == id)
            .ok_or_else(|| LiveError::Policy {
                detail: format!("storage policy has no row {id}"),
            })?;
        let zone = row.zone.as_deref().unwrap_or("-");
        let cap = storage
            .zones
            .iter()
            .find(|z| z.id == zone)
            .map_or(0, |z| z.cap.0);
        let _ = writeln!(
            out,
            "storage row {id} {}: {} class={:?} active_ttl={:?} zone={zone} cap_bytes={cap} on_cap={}",
            row.name, row.path, row.class, row.active_ttl, row.on_cap
        );
    }
    let multiplier = storage.preflight.write_multiplier.0;
    let _ = writeln!(
        out,
        "storage preflight: free >= max({} bytes, {}.{:03} x planned write) before each staging job; watermark: rollup staging stops at W4 (ARCHITECTURE §3-7: only ledger P0/P1, protection, Tape), the Tape keeps writing until ENOSPC, census failure = W1",
        storage.preflight.min_free.0,
        multiplier / 1000,
        multiplier % 1000
    );
    Ok(())
}
