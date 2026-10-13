//! Synthetic fixtures for the trigger grammar and entry intent tests: one zone `[100, 101]`,
//! mid 100.5, A_s = 2.0 (ε = 0.5, retest band 0.3, build zone 1.0), tick 0.01, 1H cards, TOUCH at
//! 01:00 UTC on 2026-09-18.
#![allow(dead_code)]

use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, BarRef, BarRefFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::{CardId, EpisodeId, LevelId, LevelTrackId, RecipeId, TouchId, ViewId};
use crypto_domain::level::{
    EpisodeGeom, EpisodeGeomFields, HeldShape, LevelEvent, LevelEventFields, LevelEventKind,
    LsmPhase, LsmRow,
};
use crypto_domain::num::{Dur, Px, Ts, Vol};
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage, ScenarioLifecycle, ZoneBand};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::Rank;
use crypto_map::policy::LsmPolicy;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::trigger::{
    CardContext, ConfirmationPricing, EntryPolicy, EntryRules, FeedSlice, FeedStatus, NoTrigger,
    Qualification, StageInputs, TriggerBar, TriggerFeed, TriggerHit, qualify_stage,
};

pub type TestResult = Result<(), Box<dyn Error>>;
pub type Fallible<T> = Result<T, Box<dyn Error>>;

pub const TRACK: LevelTrackId = LevelTrackId(7);
pub const EPISODE: EpisodeId = EpisodeId(3);
pub const TOUCH: TouchId = TouchId(11);

/// 2026-09-18T00:00:00Z in µs.
const DAY_START: i64 = 1_789_689_600_000_000;

/// Decimal text → `Px`; a malformed literal becomes `i64::MIN`, which equals no real price and
/// fails every bar check, so a typo can only fail a test.
pub fn p(text: &str) -> Px {
    Px::from_decimal_str(text).unwrap_or(Px(i64::MIN))
}

/// 2026-09-18 00:00 UTC + `minutes`.
pub fn at(minutes: i64) -> Ts {
    Ts(DAY_START + minutes * Dur::MINUTE.0)
}

static ENTRY: EntryPolicy = EntryPolicy::v3_initial();
/// The v59/v60 zone-capped CONFIRMATION · CONVICTION arm (D-57 ② off).
static ENTRY_ZONE: EntryPolicy = {
    let mut policy = EntryPolicy::v3_initial();
    policy.confirmation_pricing = ConfirmationPricing::Zone;
    policy
};
static LSM: LsmPolicy = LsmPolicy::v3_initial();
static CARD: ScenarioPolicy = ScenarioPolicy::v3_initial();

/// §12 initial rules: the entry policy with the one `LsmPolicy` and `ScenarioPolicy`.
pub fn policy() -> EntryRules<'static> {
    EntryRules {
        entry: &ENTRY,
        lsm: &LSM,
        card: &CARD,
    }
}

/// [`policy`] with `entry.confirmation_pricing = ZONE` (the v59/v60 arm, D-57 ② off).
pub fn zone_policy() -> EntryRules<'static> {
    EntryRules {
        entry: &ENTRY_ZONE,
        ..policy()
    }
}

/// `(open, high, low, close)` as decimal text.
pub type Ohlc<'a> = (&'a str, &'a str, &'a str, &'a str);

pub fn bar(tf: Tf, open_minute: i64, ohlc: Ohlc<'_>) -> Fallible<TriggerBar> {
    let (open, high, low, close) = ohlc;
    let bar = Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::ETH,
            origin: SeriesOrigin::Native,
        },
        tf,
        open_time: at(open_minute),
        open: p(open),
        high: p(high),
        low: p(low),
        close: p(close),
        volume: Vol(0),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?;
    let available_at = bar.close_time()?;
    Ok(TriggerBar { bar, available_at })
}

/// Contiguous bars of `tf` from `first_open_minute`.
pub fn series(tf: Tf, first_open_minute: i64, rows: &[Ohlc<'_>]) -> Fallible<Vec<TriggerBar>> {
    let step = tf.fixed_interval().map_or(0, |d| d.0 / Dur::MINUTE.0);
    let mut out = Vec::with_capacity(rows.len());
    for (index, row) in (0i64..).zip(rows) {
        out.push(bar(tf, first_open_minute + step * index, *row)?);
    }
    Ok(out)
}

/// `count` flat bars at `price`.
pub fn flat(
    tf: Tf,
    first_open_minute: i64,
    count: usize,
    price: &str,
) -> Fallible<Vec<TriggerBar>> {
    series(
        tf,
        first_open_minute,
        &vec![(price, price, price, price); count],
    )
}

pub fn geometry() -> Fallible<EpisodeGeom> {
    Ok(EpisodeGeom::try_from(EpisodeGeomFields {
        lo: p("100"),
        hi: p("101"),
        mid: p("100.5"),
        eps: p("0.5"),
        a_f64: 2.0,
    })?)
}

/// Card on the fixture zone, TESTING since the 01:00 TOUCH, ARMED, PRIMARY, all three stages.
pub fn card(variant: CardVariant) -> Fallible<CardContext> {
    let kind = variant.kind();
    let thesis_px = match kind {
        CardKind::SB | CardKind::RB => p("99.5"),
        CardKind::SX | CardKind::RF => p("101.5"),
    };
    Ok(CardContext {
        card_id: CardId(21),
        package: None,
        symbol: Symbol::ETH,
        recipe_id: RecipeId("PB04".to_string()),
        kind,
        variant,
        rank: Rank::Primary,
        stages: vec![
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        lifecycle: ScenarioLifecycle::Armed,
        stf: Tf::H1,
        track_id: TRACK,
        phase: LsmPhase::Testing,
        phase_since: at(61),
        episode_id: EPISODE,
        touch_id: Some(TOUCH),
        episode_start: at(60),
        gapped_episode: false,
        anchor_zone: ZoneBand {
            lo: p("100"),
            hi: p("101"),
        },
        geometry: geometry()?,
        thesis_px,
        triggered_at: None,
        ttl_end: at(24 * 60),
        tick: p("0.01"),
    })
}

pub fn ready(bars: &[TriggerBar]) -> FeedSlice<'_> {
    FeedSlice {
        status: FeedStatus::Ready,
        bars,
    }
}

pub fn missing() -> FeedSlice<'static> {
    FeedSlice {
        status: FeedStatus::Missing,
        bars: &[],
    }
}

/// Feed with the three trigger slices; the sTF slice is READY and empty unless set; ATR_15m 1.0.
pub fn feed<'a>(m1: FeedSlice<'a>, m5: FeedSlice<'a>, m15: FeedSlice<'a>) -> TriggerFeed<'a> {
    TriggerFeed {
        m1,
        m5,
        m15,
        stf: ready(&[]),
        atr_15m_f64: Some(1.0),
    }
}

pub fn inputs(decision_at: Ts, feed: TriggerFeed<'_>) -> StageInputs<'_> {
    StageInputs {
        decision_at,
        feed,
        triggered_by: None,
        level_events: &[],
    }
}

pub fn qualify(
    ctx: &CardContext,
    stage: EntryStage,
    inputs: &StageInputs<'_>,
) -> Fallible<Qualification> {
    Ok(qualify_stage(ctx, stage, inputs, &policy())?)
}

/// SCOUT qualification at `decision_minute` with the three trigger slices.
pub fn scout(
    ctx: &CardContext,
    decision_minute: i64,
    m1: FeedSlice<'_>,
    m5: FeedSlice<'_>,
    m15: FeedSlice<'_>,
) -> Fallible<Qualification> {
    qualify(
        ctx,
        EntryStage::Scout,
        &inputs(at(decision_minute), feed(m1, m5, m15)),
    )
}

pub fn expect_hit(qualification: Fallible<Qualification>) -> Fallible<TriggerHit> {
    match qualification? {
        Qualification::Qualified(hit) => Ok(hit),
        Qualification::NotQualified(reason) => {
            Err(format!("expected a hit, got {reason:?}").into())
        }
    }
}

pub fn expect_none(qualification: Fallible<Qualification>) -> Fallible<NoTrigger> {
    match qualification? {
        Qualification::NotQualified(reason) => Ok(reason),
        Qualification::Qualified(hit) => Err(format!("expected no hit, got {hit:?}").into()),
    }
}

/// sTF (1H) event on the fixture track for the bar opening at `open_minute`.
pub fn level_event(kind: LevelEventKind, open_minute: i64) -> Fallible<LevelEvent> {
    use LevelEventKind as K;
    let (row, held_shape) = match kind {
        K::LevelHeld => (LsmRow::L06, Some(HeldShape::Reject)),
        K::CloseBreak => (LsmRow::L05, None),
        K::Accept => (LsmRow::L10, None),
        K::BreakFail => (LsmRow::L14, None),
        K::BreakVoid => (LsmRow::L13, None),
        _ => return Err(format!("fixture has no row for {kind:?}").into()),
    };
    let bar_ref = BarRef::try_from(BarRefFields {
        symbol: Symbol::ETH,
        tf: Tf::H1,
        open_time: at(open_minute),
        close_time: at(open_minute + 60),
    })?;
    Ok(LevelEvent::try_from(LevelEventFields {
        track_id: TRACK,
        view_id: ViewId {
            level_id: LevelId(1),
            sub_index: 0,
        },
        stf: Tf::H1,
        kind,
        lsm_row: row,
        held_shape,
        gapped: false,
        retest_hold: false,
        retest: false,
        episode_id: EPISODE,
        touch_id: Some(TOUCH),
        bar_ref,
        available_at: at(open_minute + 60),
    })?)
}

/// SB-R SCOUT hit: the 5m R(bar) opening at 01:05 (low 100.5, close 101.8), decided at 01:10.
pub fn sb_scout_hit(ctx: &CardContext) -> Fallible<TriggerHit> {
    let m5 = series(
        Tf::M5,
        60,
        &[
            ("101.5", "101.6", "101.2", "101.4"),
            ("101.4", "102.0", "100.5", "101.8"),
        ],
    )?;
    let m1 = flat(Tf::M1, 65, 5, "101.8")?;
    let m15 = flat(Tf::M15, 45, 1, "101.5")?;
    expect_hit(scout(ctx, 70, ready(&m1), ready(&m5), ready(&m15)))
}

/// RB fixture: 15m 00:45 closes 100.9, 15m 01:00 closes 101.6 ≥ hi + ε_trig (ε_trig = 0.25 ·
/// ATR_15m 1.0), then 1m bars from 01:15 with lows 101.2, 101.35, 101.4, 101.4 (band edge 101.3).
pub fn rb_feed_bars() -> Fallible<[Vec<TriggerBar>; 3]> {
    let m15 = series(
        Tf::M15,
        45,
        &[
            ("100.6", "100.95", "100.5", "100.9"),
            ("100.9", "101.7", "100.8", "101.6"),
        ],
    )?;
    let m1 = series(
        Tf::M1,
        75,
        &[
            ("101.5", "101.6", "101.2", "101.5"),
            ("101.5", "101.6", "101.35", "101.5"),
            ("101.5", "101.7", "101.4", "101.6"),
            ("101.6", "101.7", "101.4", "101.6"),
        ],
    )?;
    let m5 = flat(Tf::M5, 70, 1, "101.5")?;
    Ok([m1, m5, m15])
}

/// Inputs at 02:00 carrying the card's TRIGGERED event.
pub fn with_event(event: &LevelEvent) -> StageInputs<'_> {
    StageInputs {
        triggered_by: Some(event),
        ..inputs(at(120), feed(ready(&[]), ready(&[]), ready(&[])))
    }
}

/// 1H lows 102, 101, 100 (pivot), 100.8, 101.2, 100.6 (pivot, higher), 101.0, 101.3 closing 101.6.
pub fn conviction_stf_bars() -> Fallible<Vec<TriggerBar>> {
    let rows = [
        ("102.4", "102.9", "102.0", "102.4"),
        ("101.4", "101.9", "101.0", "101.4"),
        ("100.4", "100.9", "100.0", "100.4"),
        ("101.2", "101.7", "100.8", "101.2"),
        ("101.6", "102.1", "101.2", "101.6"),
        ("101.0", "101.5", "100.6", "101.0"),
        ("101.4", "101.9", "101.0", "101.4"),
        ("101.6", "102.1", "101.3", "101.6"),
    ];
    series(Tf::H1, 0, &rows)
}
