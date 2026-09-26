//! Series checks, trigger ε, time boxes, consume keys and event construction shared by the trigger
//! evaluators (PB-CORE 공통 트리거 문법: 가용 시점 · 유효시간 · 소비 키).
use serde::Serialize;

use crypto_domain::bar::BarRef;
use crypto_domain::ids::{Digest32, EpisodeId, LevelTrackId, TouchId, canonical_digest};
use crypto_domain::num::{E8, Px, Rate, Ts};
use crypto_domain::scenario::CardKind;
use crypto_domain::time::Tf;
use crypto_domain::trigger::{PriceBasis, TriggerEvent, TriggerEventFields, TriggerEventKind};
use crypto_map::lsm::geometry::compute_a_multiple;

use super::input_error;
use super::{CardContext, EntryRules, FeedSlice, FeedStatus, TriggerBar, TriggerError};

/// Hash tag of [`ConsumeKeyFields`] (§5-6 tag form).
pub const CONSUME_KEY_TAG: &str = "crypto.v3.TriggerConsumeKey.v1";

pub(super) fn wide(px: Px) -> i128 {
    i128::from(px.0)
}

/// `part ≥ k · whole` exactly (`k` e8).
pub(super) fn is_share_at_least(part: i128, whole: i128, k: Rate) -> bool {
    part * i128::from(E8) >= i128::from(k.0) * whole
}

/// A READY slice holds finalized bars of `tf`, contiguous and in time order, each available at or
/// before `decision_at` (no lookahead). A MISSING slice is not read.
pub(super) fn validate_series(
    slice: &FeedSlice<'_>,
    tf: Tf,
    decision_at: Ts,
) -> Result<(), TriggerError> {
    if slice.status == FeedStatus::Missing {
        return Ok(());
    }
    let mut previous_close: Option<Ts> = None;
    for item in slice.bars {
        let close = item.bar.close_time()?;
        if item.bar.tf != tf {
            return Err(input_error("the bars of a slice share its timeframe"));
        }
        if !item.bar.finalized {
            return Err(input_error(
                "trigger bars are finalized (confirmed-bar grammar)",
            ));
        }
        if item.available_at < close {
            return Err(input_error("available_at >= bar close"));
        }
        if item.available_at > decision_at {
            return Err(input_error(
                "no bar is read before its available_at (lookahead)",
            ));
        }
        if previous_close.is_some_and(|previous| previous != item.bar.open_time) {
            return Err(input_error(
                "a READY slice is contiguous and ordered; a hole is a MISSING feed",
            ));
        }
        previous_close = Some(close);
    }
    Ok(())
}

/// The bar holds or follows the episode start (see `CardContext::episode_start`).
pub(super) fn counts_for_episode(
    bar: &TriggerBar,
    episode_start: Ts,
) -> Result<bool, TriggerError> {
    Ok(bar.bar.close_time()? > episode_start)
}

/// ε_trig = max(tick, `trig.eps_k` · A_trig), ceil; `None` without a usable ATR_15m (a missing
/// term is never replaced by 0, PB-CORE note under the event table).
pub(super) fn compute_trigger_eps(
    atr_15m: Option<f64>,
    tick: Px,
    policy: &EntryRules<'_>,
) -> Result<Option<Px>, TriggerError> {
    let Some(atr) = atr_15m.filter(|atr| atr.is_finite() && *atr > 0.0) else {
        return Ok(None);
    };
    Ok(Some(
        compute_a_multiple(policy.entry.trig_eps_k, atr)?.max(tick),
    ))
}

/// Exclusive end of a time box of `bars` bars of `tf` counted from the first `tf` boundary at or
/// after `from` (a partly elapsed bar is not counted).
pub(super) fn compute_time_box_end(tf: Tf, from: Ts, bars: u32) -> Result<Ts, TriggerError> {
    let open = tf.bar_open(from)?;
    let start = if open == from {
        from
    } else {
        tf.bar_close(open)?
    };
    let interval = tf
        .fixed_interval()
        .ok_or(input_error("a time box timeframe has a fixed interval"))?;
    Ok(start.checked_add(interval.checked_mul(i64::from(bars))?)?)
}

/// Identity of one market trigger for one card kind (module doc "Decisions": no `card_id`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConsumeKeyFields {
    pub track_id: LevelTrackId,
    pub stf: Tf,
    pub episode_id: EpisodeId,
    pub touch_id: Option<TouchId>,
    pub kind: CardKind,
    pub event: TriggerEventKind,
    pub trigger_tf: Tf,
    pub bar_close_time: Ts,
}

/// `canonical_digest(CONSUME_KEY_TAG, fields)`; `u64` ids as 16 lowercase hex digits (canonical
/// JSON holds integers within i64 only, §5-6).
pub fn compute_consume_key(fields: &ConsumeKeyFields) -> Result<Digest32, TriggerError> {
    #[derive(Serialize)]
    struct Wire {
        track_id: String,
        stf: Tf,
        episode_id: String,
        touch_id: Option<String>,
        kind: CardKind,
        event: TriggerEventKind,
        trigger_tf: Tf,
        bar_close_time: Ts,
    }
    let wire = Wire {
        track_id: format!("{:016x}", fields.track_id.0),
        stf: fields.stf,
        episode_id: format!("{:016x}", fields.episode_id.0),
        touch_id: fields.touch_id.map(|touch| format!("{:016x}", touch.0)),
        kind: fields.kind,
        event: fields.event,
        trigger_tf: fields.trigger_tf,
        bar_close_time: fields.bar_close_time,
    };
    Ok(canonical_digest(CONSUME_KEY_TAG, &wire)?)
}

/// Episode lineage a trigger is keyed on: the card's running episode for trigger-TF bars, the
/// `LevelEvent`'s own ids for sTF events.
#[derive(Debug, Clone, Copy)]
pub(super) struct Lineage {
    pub(super) episode_id: EpisodeId,
    pub(super) touch_id: Option<TouchId>,
}

impl Lineage {
    pub(super) fn read_card(ctx: &CardContext) -> Lineage {
        Lineage {
            episode_id: ctx.episode_id,
            touch_id: ctx.touch_id,
        }
    }
}

/// Close-based trigger on `bar_ref` (price basis = observed bar price, EXEC-01; no
/// `ORDER_AMBIGUOUS`: a close-based trigger has no intra-bar order).
pub(super) fn build_trigger_event(
    ctx: &CardContext,
    event: TriggerEventKind,
    bar_ref: BarRef,
    available_at: Ts,
    lineage: Lineage,
) -> Result<TriggerEvent, TriggerError> {
    let consume_key = compute_consume_key(&ConsumeKeyFields {
        track_id: ctx.track_id,
        stf: ctx.stf,
        episode_id: lineage.episode_id,
        touch_id: lineage.touch_id,
        kind: ctx.kind,
        event,
        trigger_tf: bar_ref.tf,
        bar_close_time: bar_ref.close_time,
    })?;
    Ok(TriggerEvent::try_from(TriggerEventFields {
        card_id: ctx.card_id,
        recipe_id: ctx.recipe_id.clone(),
        event,
        trigger_tf: bar_ref.tf,
        bar_ref,
        price_basis: PriceBasis::Bar,
        available_at,
        consume_key,
        ambiguity: None,
    })?)
}
