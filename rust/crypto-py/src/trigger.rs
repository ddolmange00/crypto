//! `evaluate_trigger` binding (ARCHITECTURE.md §1-1 row 10; STRATEGY §5 PB-CORE · SC-CORE 단계표).
//!
//! Delegates to [`crypto_scenario::trigger::qualify_stage`] only; every stage/consumption/
//! invalidation rule stays in that module. `EntryRules` (the `trig.*`/`lsm.*`/`card.*` policy
//! triple) is fixed at the canon `v3_initial()` values — no ablation override wired through this
//! boundary yet (canon silent on a crypto-py policy override contract; matches `map_snapshot`'s
//! same decision).
//!
//! **No `serde`/`serde_json`** (task brief: no new Cargo dependencies): `CardContext`,
//! `TriggerFeed` and `LevelEvent` are not carried as Arrow IPC bytes (they are a nested object
//! graph, not tabular) but as native Python `dict`/`list` arguments, extracted with PyO3's own
//! `#[derive(FromPyObject)]` (`from_item_all`, plain `get_item` reads — no JSON layer). The task
//! brief's "bars passed as Arrow IPC" names `map_snapshot`'s input specifically; this function's
//! feed bars are small (a handful of confirmed bars per timeframe) and are carried the same way as
//! the rest of the request for one consistent, dependency-free boundary. The result is returned as
//! a typed Python `dict`, not bytes, matching the brief's "evaluate_trigger returns a typed
//! result".
use pyo3::prelude::*;
use pyo3::types::PyDict;

use crypto_domain::bar::{Bar, BarFields, BarRef, BarRefFields, SeriesId};
use crypto_domain::ids::{CardId, EpisodeId, LevelId, LevelTrackId, RecipeId, TouchId, ViewId};
use crypto_domain::level::{EpisodeGeom, EpisodeGeomFields, LevelEvent, LevelEventFields};
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::scenario::ZoneBand;
use crypto_map::policy::LsmPolicy;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::trigger::{
    CardContext, EntryPolicy, EntryRules, FeedSlice, FeedStatus, NoTrigger, Qualification,
    StageInputs, TriggerBar, TriggerFeed, qualify_stage,
};

use crate::pyerr::to_value_error;
use crate::vocab::{
    format_ambiguity, format_entry_stage, format_price_basis, format_tf, format_trigger_event_kind,
    parse_card_kind, parse_card_variant, parse_entry_stage, parse_held_shape, parse_id_hex,
    parse_level_event_kind, parse_lifecycle, parse_lsm_phase, parse_lsm_row, parse_origin,
    parse_rank, parse_symbol, parse_tf, parse_venue,
};

fn parse_feed_status(text: &str) -> PyResult<FeedStatus> {
    match text {
        "READY" => Ok(FeedStatus::Ready),
        "MISSING" => Ok(FeedStatus::Missing),
        other => Err(to_value_error(format!(
            "unknown feed status `{other}` (READY|MISSING)"
        ))),
    }
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct BarArgs {
    venue: String,
    symbol: String,
    origin: String,
    tf: String,
    open_time_us: i64,
    open_e8: i64,
    high_e8: i64,
    low_e8: i64,
    close_e8: i64,
    volume_e8: i64,
    finalized: bool,
    bar_source_revision: i64,
    late: bool,
}

fn build_bar(args: &BarArgs) -> PyResult<Bar> {
    let fields = BarFields {
        series_id: SeriesId {
            venue: parse_venue(&args.venue)?,
            symbol: parse_symbol(&args.symbol)?,
            origin: parse_origin(&args.origin)?,
        },
        tf: parse_tf(&args.tf)?,
        open_time: Ts(args.open_time_us),
        open: Px(args.open_e8),
        high: Px(args.high_e8),
        low: Px(args.low_e8),
        close: Px(args.close_e8),
        volume: Vol(i128::from(args.volume_e8)),
        finalized: args.finalized,
        bar_source_revision: u32::try_from(args.bar_source_revision)
            .map_err(|error| to_value_error(format!("bar_source_revision: {error}")))?,
        late: args.late,
    };
    Bar::try_from(fields).map_err(to_value_error)
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct TriggerBarArgs {
    bar: BarArgs,
    available_at_us: i64,
}

fn build_trigger_bars(args: &[TriggerBarArgs]) -> PyResult<Vec<TriggerBar>> {
    args.iter()
        .map(|item| {
            Ok(TriggerBar {
                bar: build_bar(&item.bar)?,
                available_at: Ts(item.available_at_us),
            })
        })
        .collect()
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct FeedSliceArgs {
    status: String,
    bars: Vec<TriggerBarArgs>,
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct TriggerFeedArgs {
    m1: FeedSliceArgs,
    m5: FeedSliceArgs,
    m15: FeedSliceArgs,
    stf: FeedSliceArgs,
    atr_15m_f64: Option<f64>,
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct ZoneBandArgs {
    lo_e8: i64,
    hi_e8: i64,
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct EpisodeGeomArgs {
    lo_e8: i64,
    hi_e8: i64,
    mid_e8: i64,
    eps_e8: i64,
    a_f64: f64,
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct CardContextArgs {
    /// 16 lowercase hex digits (`crypto_domain::ids::encode_u64_id`/`parse_u64_id`).
    card_id: String,
    symbol: String,
    recipe_id: String,
    kind: String,
    variant: String,
    rank: String,
    stages: Vec<String>,
    lifecycle: String,
    stf: String,
    /// 16 lowercase hex digits.
    track_id: String,
    phase: String,
    phase_since_us: i64,
    /// 16 lowercase hex digits.
    episode_id: String,
    /// 16 lowercase hex digits, or `None`.
    touch_id: Option<String>,
    episode_start_us: i64,
    gapped_episode: bool,
    anchor_zone: ZoneBandArgs,
    geometry: EpisodeGeomArgs,
    thesis_px_e8: i64,
    triggered_at_us: Option<i64>,
    ttl_end_us: i64,
    tick_e8: i64,
}

fn build_card_context(args: &CardContextArgs) -> PyResult<CardContext> {
    let stages = args
        .stages
        .iter()
        .map(|stage| parse_entry_stage(stage))
        .collect::<PyResult<Vec<_>>>()?;
    let geometry = EpisodeGeom::try_from(EpisodeGeomFields {
        lo: Px(args.geometry.lo_e8),
        hi: Px(args.geometry.hi_e8),
        mid: Px(args.geometry.mid_e8),
        eps: Px(args.geometry.eps_e8),
        a_f64: args.geometry.a_f64,
    })
    .map_err(to_value_error)?;
    let ctx = CardContext {
        card_id: CardId(parse_id_hex(&args.card_id)?),
        package: None,
        symbol: parse_symbol(&args.symbol)?,
        recipe_id: RecipeId(args.recipe_id.clone()),
        kind: parse_card_kind(&args.kind)?,
        variant: parse_card_variant(&args.variant)?,
        rank: parse_rank(&args.rank)?,
        stages,
        lifecycle: parse_lifecycle(&args.lifecycle)?,
        stf: parse_tf(&args.stf)?,
        track_id: LevelTrackId(parse_id_hex(&args.track_id)?),
        phase: parse_lsm_phase(&args.phase)?,
        phase_since: Ts(args.phase_since_us),
        episode_id: EpisodeId(parse_id_hex(&args.episode_id)?),
        touch_id: args
            .touch_id
            .as_deref()
            .map(parse_id_hex)
            .transpose()?
            .map(TouchId),
        episode_start: Ts(args.episode_start_us),
        gapped_episode: args.gapped_episode,
        anchor_zone: ZoneBand {
            lo: Px(args.anchor_zone.lo_e8),
            hi: Px(args.anchor_zone.hi_e8),
        },
        geometry,
        thesis_px: Px(args.thesis_px_e8),
        triggered_at: args.triggered_at_us.map(Ts),
        ttl_end: Ts(args.ttl_end_us),
        tick: Px(args.tick_e8),
    };
    ctx.validate().map_err(to_value_error)?;
    Ok(ctx)
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct BarRefArgs {
    symbol: String,
    tf: String,
    open_time_us: i64,
    close_time_us: i64,
}

#[derive(FromPyObject)]
#[pyo3(from_item_all)]
pub(crate) struct LevelEventArgs {
    /// 16 lowercase hex digits.
    track_id: String,
    /// 16 lowercase hex digits (`ViewId.level_id`).
    view_level_id: String,
    view_sub_index: u32,
    stf: String,
    kind: String,
    lsm_row: String,
    held_shape: Option<String>,
    gapped: bool,
    retest_hold: bool,
    retest: bool,
    /// 16 lowercase hex digits.
    episode_id: String,
    /// 16 lowercase hex digits, or `None`.
    touch_id: Option<String>,
    bar_ref: BarRefArgs,
    available_at_us: i64,
}

fn build_level_event(args: &LevelEventArgs) -> PyResult<LevelEvent> {
    let held_shape = args
        .held_shape
        .as_deref()
        .map(parse_held_shape)
        .transpose()?;
    let bar_ref = BarRef::try_from(BarRefFields {
        symbol: parse_symbol(&args.bar_ref.symbol)?,
        tf: parse_tf(&args.bar_ref.tf)?,
        open_time: Ts(args.bar_ref.open_time_us),
        close_time: Ts(args.bar_ref.close_time_us),
    })
    .map_err(to_value_error)?;
    let fields = LevelEventFields {
        track_id: LevelTrackId(parse_id_hex(&args.track_id)?),
        view_id: ViewId {
            level_id: LevelId(parse_id_hex(&args.view_level_id)?),
            sub_index: args.view_sub_index,
        },
        stf: parse_tf(&args.stf)?,
        kind: parse_level_event_kind(&args.kind)?,
        lsm_row: parse_lsm_row(&args.lsm_row)?,
        held_shape,
        gapped: args.gapped,
        retest_hold: args.retest_hold,
        retest: args.retest,
        episode_id: EpisodeId(parse_id_hex(&args.episode_id)?),
        touch_id: args
            .touch_id
            .as_deref()
            .map(parse_id_hex)
            .transpose()?
            .map(TouchId),
        bar_ref,
        available_at: Ts(args.available_at_us),
    };
    LevelEvent::try_from(fields).map_err(to_value_error)
}

fn format_no_trigger(reason: NoTrigger) -> &'static str {
    match reason {
        NoTrigger::StfGapped => "STF_GAPPED",
        NoTrigger::ScoutFeedGapped => "SCOUT_FEED_GAPPED",
        NoTrigger::TriggerAtrMissing => "TRIGGER_ATR_MISSING",
        NoTrigger::VariantDisabled => "VARIANT_DISABLED",
        NoTrigger::GappedEpisode => "GAPPED_EPISODE",
        NoTrigger::PhaseNotEligible => "PHASE_NOT_ELIGIBLE",
        NoTrigger::NotTriggered => "NOT_TRIGGERED",
        NoTrigger::NoQualifyingEvent => "NO_QUALIFYING_EVENT",
        NoTrigger::Expired => "EXPIRED",
        NoTrigger::Invalidated => "INVALIDATED",
    }
}

/// `card_context` / `feed` / `level_events` / `triggered_by`: Python `dict`/`list` shaped per the
/// module doc (field names = the Rust struct field names above, `_e8`/`_us` suffixes for `Px`/`Ts`
/// integers, enum fields as the canon's text spelling — see `crate::vocab` — and id fields as the
/// canon's 16-lowercase-hex-digit `u64` id wire form, `crypto_domain::ids::encode_u64_id`/
/// `parse_u64_id`, lead decision 2026-09-27: never a raw Python int).
#[pyfunction]
#[pyo3(signature = (card_context, stage, decision_at_us, feed, level_events, triggered_by=None))]
pub fn evaluate_trigger(
    py: Python<'_>,
    card_context: CardContextArgs,
    stage: &str,
    decision_at_us: i64,
    feed: TriggerFeedArgs,
    level_events: Vec<LevelEventArgs>,
    triggered_by: Option<LevelEventArgs>,
) -> PyResult<Py<PyDict>> {
    let ctx = build_card_context(&card_context)?;
    let stage = parse_entry_stage(stage)?;

    let m1_bars = build_trigger_bars(&feed.m1.bars)?;
    let m5_bars = build_trigger_bars(&feed.m5.bars)?;
    let m15_bars = build_trigger_bars(&feed.m15.bars)?;
    let stf_bars = build_trigger_bars(&feed.stf.bars)?;
    let trigger_feed = TriggerFeed {
        m1: FeedSlice {
            status: parse_feed_status(&feed.m1.status)?,
            bars: &m1_bars,
        },
        m5: FeedSlice {
            status: parse_feed_status(&feed.m5.status)?,
            bars: &m5_bars,
        },
        m15: FeedSlice {
            status: parse_feed_status(&feed.m15.status)?,
            bars: &m15_bars,
        },
        stf: FeedSlice {
            status: parse_feed_status(&feed.stf.status)?,
            bars: &stf_bars,
        },
        atr_15m_f64: feed.atr_15m_f64,
    };

    let level_events = level_events
        .iter()
        .map(build_level_event)
        .collect::<PyResult<Vec<_>>>()?;
    let triggered_by = triggered_by.as_ref().map(build_level_event).transpose()?;

    let inputs = StageInputs {
        decision_at: Ts(decision_at_us),
        feed: trigger_feed,
        triggered_by: triggered_by.as_ref(),
        level_events: &level_events,
    };

    let entry_policy = EntryPolicy::v3_initial();
    let lsm_policy = LsmPolicy::v3_initial();
    let card_policy = ScenarioPolicy::v3_initial();
    let rules = EntryRules {
        entry: &entry_policy,
        lsm: &lsm_policy,
        card: &card_policy,
    };

    let qualification = qualify_stage(&ctx, stage, &inputs, &rules).map_err(to_value_error)?;

    let result = PyDict::new(py);
    match qualification {
        Qualification::Qualified(hit) => {
            result.set_item("qualified", true)?;
            result.set_item("stage", format_entry_stage(hit.stage))?;
            let event = PyDict::new(py);
            event.set_item("card_id", hit.event.card_id.to_string())?;
            event.set_item("recipe_id", hit.event.recipe_id.0.clone())?;
            event.set_item("event", format_trigger_event_kind(hit.event.event))?;
            event.set_item("trigger_tf", format_tf(hit.event.trigger_tf))?;
            event.set_item("bar_ref_symbol", hit.event.bar_ref.symbol.code())?;
            event.set_item("bar_ref_tf", format_tf(hit.event.bar_ref.tf))?;
            event.set_item("bar_ref_open_time_us", hit.event.bar_ref.open_time.0)?;
            event.set_item("bar_ref_close_time_us", hit.event.bar_ref.close_time.0)?;
            event.set_item("price_basis", format_price_basis(hit.event.price_basis))?;
            event.set_item("available_at_us", hit.event.available_at.0)?;
            event.set_item("consume_key", hit.event.consume_key.to_hex())?;
            event.set_item("ambiguity", hit.event.ambiguity.map(format_ambiguity))?;
            result.set_item("event", event)?;
            result.set_item("valid_until_us", hit.valid_until.map(|ts| ts.0))?;
            result.set_item("degraded", hit.degraded)?;
        }
        Qualification::NotQualified(reason) => {
            result.set_item("qualified", false)?;
            result.set_item("reason", format_no_trigger(reason))?;
        }
    }
    Ok(result.unbind())
}
