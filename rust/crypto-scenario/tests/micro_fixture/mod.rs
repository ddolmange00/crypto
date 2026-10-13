//! Rollup, capability and routed-stage fixtures for `microstructure.rs`: zone `[100, 101]`, 1m
//! rollups around 01:03..01:06 on 2026-09-18, windows shortened to flow 4 / recent 2 minutes.
#![allow(dead_code)]

use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::capability::CapabilityState;
use crypto_domain::num::{Dur, E8, Px, Qty, Ts, Vol};
use crypto_domain::scenario::CardVariant;
use crypto_domain::shadow::FillArm;
use crypto_domain::time::Tf;
use crypto_scenario::evidence::EvidenceVerdict;
use crypto_scenario::intent::{BestQuote, IntentRequest, StageDecision, build_entry_intent};
use crypto_scenario::micro::{
    AggIdRange, BookMinute, BookMinuteStats, BookRevision, BookRollup1m, BookTop, FeatureState,
    MicroEvidence, MicroFeature, MicroInputs, MicroPolicy, MicroSilence, NotReady,
    OfiRollupBuilder, OneMinuteBars, RevisionKind, ScoutRoute, TapeMinute, TradeMinuteStats,
    TradeRollup1m, evaluate_micro_evidence,
};
use crypto_scenario::tags::SymbolCapabilities;
use crypto_scenario::trigger::{
    CardContext, EntryRules, FeedSlice, FeedStatus, Qualification, TriggerBar, TriggerHit,
    TriggerLedger,
};

use crate::trigger_fixture::*;

pub const READY: CapabilityState = CapabilityState::Ready;
pub const MISSING: CapabilityState = CapabilityState::Missing;

pub fn small() -> MicroPolicy {
    MicroPolicy {
        flow_window_1m: 4,
        recent_window_1m: 2,
        ..MicroPolicy::v3_initial()
    }
}

pub fn qty(units: i64) -> Qty {
    Qty(units * E8)
}

pub fn vol(units: i64) -> Vol {
    Vol(i128::from(units) * i128::from(E8))
}

pub fn top(bid: &str, ask: &str, bid_depth: i64) -> BookTop {
    BookTop {
        bid: p(bid),
        bid_qty: qty(1),
        ask: p(ask),
        ask_qty: qty(1),
        bid_depth: qty(bid_depth),
        ask_depth: qty(10),
    }
}

pub fn second(minute: i64, seconds: i64) -> Ts {
    Ts(at(minute).0 + seconds * Dur::SECOND.0)
}

pub fn revision(kind: RevisionKind, id: u64, pu: u64, time: Ts, top: BookTop) -> BookRevision {
    BookRevision {
        kind,
        update_id: id,
        previous_update_id: pu,
        event_time: time,
        available_at: time,
        top,
    }
}

pub fn diff(id: u64, time: Ts, top: BookTop) -> BookRevision {
    revision(RevisionKind::Diff, id, id - 1, time, top)
}

/// Coherent book minute whose close is `close` (bid low / ask high = the close prices).
pub fn book_minute(minute: i64, ofi_units: i64, close: BookTop, bid_low: &str) -> BookRollup1m {
    BookRollup1m {
        open_time: at(minute),
        available_at: at(minute + 1),
        minute: BookMinute::Coherent(BookMinuteStats {
            ofi_e8: i128::from(ofi_units) * i128::from(E8),
            revisions: 1,
            last_update_id: u64::try_from(minute).unwrap_or(0),
            close,
            bid_low: p(bid_low),
            ask_high: close.ask,
        }),
    }
}

/// Complete trade minute with one aggTrade id per minute (contiguous across minutes).
pub fn trade_minute(minute: i64, buy: i64, sell: i64) -> TradeRollup1m {
    let id = u64::try_from(minute).unwrap_or(0);
    TradeRollup1m {
        open_time: at(minute),
        available_at: at(minute + 1),
        tape: TapeMinute::Complete(TradeMinuteStats {
            taker_buy: vol(buy),
            taker_sell: vol(sell),
            agg_ids: Some(AggIdRange {
                first: id,
                last: id,
            }),
        }),
    }
}

pub fn inputs_at<'a>(
    decision_minute: i64,
    trades: &'a [TradeRollup1m],
    books: &'a [BookRollup1m],
) -> MicroInputs<'a> {
    MicroInputs {
        decision_at: at(decision_minute),
        trade: READY,
        book: READY,
        trades,
        books,
    }
}

pub fn state_of<T>(state: FeatureState<T>) -> Option<NotReady> {
    match state {
        FeatureState::Ready(_) => None,
        FeatureState::NotReady(cause) => Some(cause),
    }
}

/// The trigger fixture's 1m SWEEP_RECLAIM of lo = 100: sweep at 01:02, reclaim close 100.2 at
/// 01:06 (bar 5), decided at 01:07.
pub fn sweep_bars() -> Fallible<Vec<TriggerBar>> {
    let below = ("100", "100.05", "100", "100");
    let mut bars = series(
        Tf::M1,
        62,
        &[("100.4", "100.5", "99.5", "99.8"), below, below, below],
    )?;
    bars.push(bar(Tf::M1, 66, ("100", "100.3", "100", "100.2"))?);
    Ok(bars)
}

/// Book and trade minutes 01:03..01:06 at a support test, decided at 01:07: OFI −5, −5 then +4,
/// +4; start minute 01:04 closes inside the zone with bid depth 10; 01:05 and 01:06 touch the zone
/// and close at or above lo with taker sells 6 + 6 = 12 ≥ depth, depth back to 12; CVD −2, −2 then
/// +3, +3; taker buy 20 > sell 18.
pub fn support_test() -> (Vec<TradeRollup1m>, Vec<BookRollup1m>) {
    let trades = vec![
        trade_minute(63, 1, 3),
        trade_minute(64, 1, 3),
        trade_minute(65, 9, 6),
        trade_minute(66, 9, 6),
    ];
    let books = vec![
        book_minute(63, -5, top("100.3", "100.32", 10), "100.3"),
        book_minute(64, -5, top("100.05", "100.07", 10), "100.05"),
        book_minute(65, 4, top("100", "100.02", 7), "99.95"),
        book_minute(66, 4, top("100.18", "100.2", 12), "100"),
    ];
    (trades, books)
}

pub fn micro_evidence(
    ctx: &CardContext,
    inputs: &MicroInputs<'_>,
    m1: OneMinuteBars<'_>,
) -> Fallible<Vec<MicroEvidence>> {
    Ok(evaluate_micro_evidence(
        ctx,
        inputs,
        m1,
        &small(),
        &policy(),
    )?)
}

pub fn verdicts(items: &[MicroEvidence]) -> Vec<(MicroFeature, EvidenceVerdict)> {
    items
        .iter()
        .map(|item| (item.feature, item.verdict))
        .collect()
}

pub fn item(items: &[MicroEvidence], feature: MicroFeature) -> Fallible<MicroEvidence> {
    items
        .iter()
        .find(|item| item.feature == feature)
        .copied()
        .ok_or_else(|| format!("no item for {feature:?}").into())
}

/// Symbol capabilities with D1 · 4H · 1H READY and the given trigger TFs and BOOK.
pub fn caps(
    m1: CapabilityState,
    m5: CapabilityState,
    m15: CapabilityState,
    book: CapabilityState,
) -> SymbolCapabilities {
    SymbolCapabilities {
        bars: BTreeMap::from([
            (Tf::D1, READY),
            (Tf::H4, READY),
            (Tf::H1, READY),
            (Tf::M15, m15),
            (Tf::M5, m5),
            (Tf::M1, m1),
        ]),
        book,
        funding: READY,
    }
}

/// A trigger slice with the route's status (a MISSING feed is not read).
pub fn routed<'a>(status: FeedStatus, bars: &'a [TriggerBar]) -> FeedSlice<'a> {
    match status {
        FeedStatus::Ready => ready(bars),
        FeedStatus::Missing => missing(),
    }
}

pub fn routed_scout(
    ctx: &CardContext,
    route: &ScoutRoute,
    decision_minute: i64,
    [m1, m5, m15]: [&[TriggerBar]; 3],
) -> Fallible<Qualification> {
    scout(
        ctx,
        decision_minute,
        routed(route.m1, m1),
        routed(route.m5, m5),
        routed(route.m15, m15),
    )
}

/// The sweep fixture with its 5m and 15m context bars.
pub fn sweep_feed() -> Fallible<[Vec<TriggerBar>; 3]> {
    Ok([
        sweep_bars()?,
        flat(Tf::M5, 60, 1, "99.9")?,
        flat(Tf::M15, 45, 1, "100.4")?,
    ])
}

/// The trigger fixture's 5m R(bar) (01:05 bar: low 100.5, close 101.8), decided at 01:10.
pub fn reject_feed() -> Fallible<[Vec<TriggerBar>; 3]> {
    Ok([
        flat(Tf::M1, 65, 5, "101.8")?,
        series(
            Tf::M5,
            60,
            &[
                ("101.5", "101.6", "101.2", "101.4"),
                ("101.4", "102.0", "100.5", "101.8"),
            ],
        )?,
        flat(Tf::M15, 45, 1, "101.5")?,
    ])
}

pub fn as_slices(bars: &[Vec<TriggerBar>; 3]) -> [&[TriggerBar]; 3] {
    [&bars[0], &bars[1], &bars[2]]
}

/// Stage decision for `hit` with the route's quote (book 101.2 / 101.21), p* = `room`.
pub fn routed_intent(
    ctx: &CardContext,
    hit: &TriggerHit,
    route: &ScoutRoute,
    room: &str,
) -> Fallible<StageDecision> {
    routed_intent_with(ctx, hit, route, room, &policy())
}

/// [`routed_intent`] under `rules` (e.g. `zone_policy()`, the v59/v60 CONFIRMATION · CONVICTION
/// pricing arm).
pub fn routed_intent_with(
    ctx: &CardContext,
    hit: &TriggerHit,
    route: &ScoutRoute,
    room: &str,
    rules: &EntryRules<'_>,
) -> Fallible<StageDecision> {
    let quote = Some(BestQuote {
        bid: p("101.2"),
        ask: p("101.21"),
    });
    let req = IntentRequest {
        ctx,
        hit,
        decision_at: hit.event.available_at,
        quote: route.stage_quote(quote),
        room_limit_px: p(room),
        reference_px: None,
        open_orders: &[],
        btc_support_held: None,
    };
    Ok(build_entry_intent(
        &req,
        &mut TriggerLedger::default(),
        |_| true,
        rules,
    )?)
}

/// `(peg_to_best, limit)` of a posted stage.
pub fn posted(decision: StageDecision) -> Fallible<(bool, Px)> {
    match decision {
        StageDecision::Post { intent, limit_px } => {
            Ok((intent.body.limit_policy.peg_to_best, limit_px))
        }
        other => Err(format!("expected a post, got {other:?}").into()),
    }
}

pub fn arms(list: &[FillArm]) -> BTreeSet<FillArm> {
    list.iter().copied().collect()
}

/// Evidence of a `variant` card on the zone at 01:07 with the sweep fixture's 1m bars.
pub fn support_evidence(
    variant: CardVariant,
    trades: &[TradeRollup1m],
    books: &[BookRollup1m],
) -> Fallible<Vec<MicroEvidence>> {
    let bars = sweep_bars()?;
    let m1 = OneMinuteBars {
        state: READY,
        bars: &bars,
    };
    micro_evidence(&card(variant)?, &inputs_at(67, trades, books), m1)
}

pub fn silence(items: &[MicroEvidence], feature: MicroFeature) -> Fallible<Option<MicroSilence>> {
    Ok(item(items, feature)?.silence)
}

pub fn verdict(items: &[MicroEvidence], feature: MicroFeature) -> Fallible<EvidenceVerdict> {
    Ok(item(items, feature)?.verdict)
}

/// T03c revisions: snapshot 10 at 00:00:10, diffs 11..14 in minutes 1..4; in minute 5 diff 20 with
/// `pu` 18 ≠ 14 (sequence gap) and diffs 21, 22 (minute 6) chaining only onto it, all showing a
/// spoofed book; snapshot 30 and diff 31 in minute 7 (`base`); diffs 32..35 in minutes 8..11
/// (`recovered`). Returns `(revisions, base, recovered)`.
pub fn gap_recovery_revisions() -> (Vec<BookRevision>, BookTop, BookTop) {
    let calm = top("100.5", "100.52", 10);
    let spoofed = top("100.9", "100.92", 90);
    let base = top("100.4", "100.42", 10);
    let recovered = top("100.45", "100.47", 14);
    let mut revisions = vec![revision(RevisionKind::Snapshot, 10, 0, second(0, 10), calm)];
    revisions.extend(
        (1..=4)
            .zip(11..)
            .map(|(minute, id)| diff(id, second(minute, 10), calm)),
    );
    revisions.extend([
        revision(RevisionKind::Diff, 20, 18, second(5, 10), spoofed),
        diff(21, second(5, 30), spoofed),
        diff(22, second(6, 10), spoofed),
        revision(RevisionKind::Snapshot, 30, 0, second(7, 10), base),
        diff(31, second(7, 20), base),
    ]);
    revisions.extend(
        (8..=11)
            .zip(32..)
            .map(|(minute, id)| diff(id, second(minute, 10), recovered)),
    );
    (revisions, base, recovered)
}

/// The runtime's order: seal at every 1m barrier before the minute's revisions, then at `end`.
pub fn seal_at_barriers(revisions: &[BookRevision], end: Ts) -> Fallible<Vec<BookRollup1m>> {
    let mut builder = OfiRollupBuilder::default();
    let mut books = Vec::new();
    for rev in revisions {
        books.extend(builder.seal_through(Tf::M1.bar_open(rev.event_time)?)?);
        books.extend(builder.apply_revision(rev)?);
    }
    books.extend(builder.seal_through(end)?);
    Ok(books)
}

/// Snapshot 100 and diff 101 in minute 0, diffs 102..104 in minute 1, nothing in minute 2, diff
/// 105 in minute 3. Returns the five tops and the revisions.
pub fn quiet_minute_revisions() -> ([BookTop; 5], Vec<BookRevision>) {
    let tops = [
        top("100", "100.1", 10),
        top("100.02", "100.1", 11),
        top("100.02", "100.08", 12),
        top("99.98", "100.08", 9),
        top("100.01", "100.09", 10),
    ];
    let revisions = vec![
        revision(RevisionKind::Snapshot, 100, 0, second(0, 10), tops[0]),
        diff(101, second(0, 20), tops[1]),
        diff(102, second(1, 5), tops[2]),
        diff(103, second(1, 30), tops[3]),
        diff(104, second(1, 50), tops[4]),
        diff(105, second(3, 1), tops[4]),
    ];
    (tops, revisions)
}
