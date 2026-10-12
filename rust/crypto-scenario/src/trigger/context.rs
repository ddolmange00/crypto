//! Card context: what the scenario book hands the trigger grammar and the entry intent builder for
//! one card at one decision barrier (PLAN I27 C50-06 · C50-07 input contract). The book builds it
//! from its `ScenarioCard`, the card track's `LsmState` and the `LevelEvent`s it has applied, via
//! [`CardContext::from_book`] (book view + LSM facts the view does not carry).
use crypto_domain::ids::{CardId, EpisodeId, LevelTrackId, RecipeId, TouchId};
use crypto_domain::level::{ApproachSide, EpisodeGeom, LsmPhase, LsmState, is_scenario_tf};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage, ScenarioLifecycle, ZoneBand};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::Rank;

use super::{TriggerError, input_error};
use crate::book::CardContext as BookCardContext;

/// One card at one decision barrier.
#[derive(Debug, Clone)]
pub struct CardContext {
    pub card_id: CardId,
    pub package: Option<Box<crypto_domain::strategy_activation::PackagePin>>,
    pub symbol: Symbol,
    /// Recipe package that supplies the stage's trigger (PB-CORE "1차·2차·3차" row); the book picks
    /// it from the card's `allowed_recipes`.
    pub recipe_id: RecipeId,
    pub kind: CardKind,
    pub variant: CardVariant,
    pub rank: Rank,
    /// The card's `stages` (SC-CORE 카드 필드 `entry_stages`). A SECONDARY SB card keeps SCOUT here
    /// so the T69 exception can apply; the rank rule itself is checked by the intent builder.
    pub stages: Vec<EntryStage>,
    pub lifecycle: ScenarioLifecycle,
    /// Card sTF (1H / 4H).
    pub stf: Tf,
    /// Card track (`LevelEvent.track_id` of the anchor view's LSM).
    pub track_id: LevelTrackId,
    /// sTF level phase now (`LsmState.phase`).
    pub phase: LsmPhase,
    /// `bar_ref.close_time` of the `LevelEvent` that entered `phase` (TOUCH for TESTING,
    /// CLOSE_BREAK for BROKEN_PROV).
    pub phase_since: Ts,
    /// Running episode (`LsmState.episode_id`) and its TOUCH (`LsmState.touch_id`).
    pub episode_id: EpisodeId,
    pub touch_id: Option<TouchId>,
    /// Start of `episode_id`: the TOUCH event's `bar_ref.open_time` (the touching bar counts), or
    /// the `bar_ref.close_time` of the BREAK_FAIL that re-froze a new episode (L14). A trigger bar
    /// counts for the episode when it closes after this instant.
    pub episode_start: Ts,
    /// The episode opened with `CLOSE_BREAK[GAPPED]` (L03 GAP_THROUGH): no breakout SCOUT (T95).
    pub gapped_episode: bool,
    /// Card `anchor_zone` (sTF view band), copied into the intent's `zone_band`.
    pub anchor_zone: ZoneBand,
    /// Episode geometry frozen at TOUCH (`lo, hi, mid, ε, A = A_s`); every trigger and stage price
    /// reads it (PARAM-00 header: A_s = the card sTF's frozen ATR).
    pub geometry: EpisodeGeom,
    /// Thesis line I (SC-CORE 논지선 I: long `lo − ε`, short `hi + ε`).
    pub thesis_px: Px,
    /// Bar close of the card's TRIGGERED `LevelEvent` (`LevelEventKey.bar_close_time`); `None`
    /// before TRIGGERED.
    pub triggered_at: Option<Ts>,
    /// End of the card TTL (sTF close times, gapped bars included); no stage outlives it.
    pub ttl_end: Ts,
    pub tick: Px,
}

/// Facts of the card's LSM track that neither `LsmState` nor the book view carries (the caller keeps
/// them from the `LevelEvent`s it applied).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TrackFacts {
    /// `bar_ref.close_time` of the event that entered `LsmState.phase`.
    pub phase_since: Ts,
    /// See [`CardContext::episode_start`].
    pub episode_start: Ts,
    /// The running episode opened with `CLOSE_BREAK[GAPPED]` (T95).
    pub gapped_episode: bool,
}

impl CardContext {
    /// Book view → trigger context. Card fields come from the book (`card`, `triggered_by`,
    /// `ttl_deadline`); phase, episode and touch from the live `LsmState` of the card's track (touch
    /// falls back to the card's binding once the track has left the episode, e.g. IDLE after
    /// ACCEPT); geometry = the card's pinned episode geometry, else the track's frozen one.
    /// `recipe_id` must be one of the card's `allowed_recipes`; `tick` is the instrument tick (the
    /// view carries none).
    pub fn from_book(
        book: &BookCardContext<'_>,
        state: &LsmState,
        facts: TrackFacts,
        recipe_id: &RecipeId,
        tick: Px,
    ) -> Result<CardContext, TriggerError> {
        let card = book.card;
        if state.track_id != card.track_id || state.stf != card.scenario_tf {
            return Err(input_error("the LSM state is the card's track and sTF"));
        }
        if !card.allowed_recipes.contains(recipe_id) {
            return Err(input_error(
                "recipe_id is one of the card's allowed_recipes",
            ));
        }
        let geometry = card.pinned_geometry.or(state.geom).ok_or(input_error(
            "a trigger needs a frozen episode geometry (the card or its track is past TOUCH)",
        ))?;
        let ctx = CardContext {
            card_id: card.card_id,
            package: card.pin.package.clone(),
            symbol: card.symbol,
            recipe_id: recipe_id.clone(),
            kind: card.kind,
            variant: card.variant,
            rank: card.rank,
            stages: card.stages.clone(),
            lifecycle: card.lifecycle,
            stf: card.scenario_tf,
            track_id: card.track_id,
            phase: state.phase,
            phase_since: facts.phase_since,
            episode_id: state.episode_id,
            touch_id: state.touch_id.or(card.touch_id),
            episode_start: facts.episode_start,
            gapped_episode: facts.gapped_episode,
            anchor_zone: card.anchor_zone,
            geometry,
            thesis_px: card.thesis_px,
            triggered_at: book.triggered_by.map(|key| key.bar_close_time),
            ttl_end: book.ttl_deadline,
            tick,
        };
        ctx.validate()?;
        Ok(ctx)
    }

    pub fn side(&self) -> Side {
        self.kind.side()
    }

    pub fn approach_side(&self) -> ApproachSide {
        self.kind.approach_side()
    }

    /// Close back to the zone mid on the breakout's far side: a = BELOW (RB) `c ≤ mid`, a = ABOVE
    /// (SX) `c ≥ mid` (RB/SX SCOUT 취소 "15m 종가 ≤ mid", mirror).
    pub fn is_back_to_mid(&self, close: Px) -> bool {
        match self.approach_side() {
            ApproachSide::Below => close <= self.geometry.mid,
            ApproachSide::Above => close >= self.geometry.mid,
        }
    }

    /// Stated invariants of the context (a malformed context is an error, never a guess).
    pub fn validate(&self) -> Result<(), TriggerError> {
        if self.variant.kind() != self.kind {
            return Err(input_error("variant belongs to kind"));
        }
        if !is_scenario_tf(self.stf) {
            return Err(input_error("card sTF is 15m, 1H or 4H"));
        }
        if self.tick.0 <= 0 {
            return Err(input_error("tick > 0"));
        }
        if self.anchor_zone.lo > self.anchor_zone.hi {
            return Err(input_error("anchor_zone lo <= hi"));
        }
        if self.episode_start > self.phase_since {
            return Err(input_error("the phase starts inside the episode"));
        }
        Ok(())
    }
}
