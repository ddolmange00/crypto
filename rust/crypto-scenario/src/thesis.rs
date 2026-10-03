//! Thesis signals from the campaign's pinned episode geometry (STRATEGY §5 SC-CORE 「논지 = 짝
//! 발화 (캠페인 핀 기하)」, §3 OBS-05 특수 경로 "논지 판정용 핀 기하"; ARCHITECTURE §1-3
//! `crypto-map::lsm::lsm_pinned_step` → `scenario::thesis` → `campaign::thesis_health`).
//!
//! One [`PinnedThesis`] per campaign: the pinned LSM track (a copy of the live track at the first
//! fill, run on the first-fill episode geometry by `lsm_pinned_step`, never re-frozen or re-keyed)
//! and the SC-CORE reading of its events. [`apply_thesis_bar`] feeds one 1m bar or sTF close and
//! returns the pinned events, the `ThesisSignal`s with the LevelEvent each refers to, and the
//! HOLD_CHECKPOINT trigger. Pure, deterministic, PIT: a signal is available with its pinned
//! LevelEvent (`available_at` ≥ the deciding bar's close).
//!
//! SC-CORE table on the pinned events (`a` = the pinned track's approach side):
//! - **Rejection reading** — SB · RF (SB-R/S/F, RF-R/U/F), and RB · SX after their own ACCEPT on the
//!   pinned level (the flipped zone): CLOSE_BREAK (L05 · L03 · L15, the first opposite BEYOND
//!   close) = RISK; BREAK_FAIL (L14, back to ≥ mid for SB / ≤ mid for RF) while RISK stands =
//!   RISK_CLEARED (T50); ACCEPT = pair fire — BEYOND close #2 = ACCEPT_against (L10), the retest
//!   of the broken side = RETEST_REJECT for a long / RETEST_HOLD against a short (L11). DEAD ·
//!   FAR_HALF closes between keep the count (L12, no signal); BREAK_VOID (L13) = HOLD_CHECKPOINT.
//! - **Acceptance reading before the own ACCEPT** — RB-R · SX filled in TESTING / BROKEN_PROV:
//!   LEVEL_HELD (L06, the RF / SB pair fire, T108) and BREAK_FAIL (L14) = pair fire; the own ACCEPT
//!   switches to the rejection reading on the flipped zone (no signal); BREAK_VOID =
//!   HOLD_CHECKPOINT (T55: 돌파형 보유분도).
//!   Every pair fire is checked against `recipe::grammar::pair_fire_predicates` (one table of death
//!   events).
//!
//! Decisions (canon silent):
//! - A rejection-reading thesis created while the pinned track is BROKEN_PROV (e.g. SB-S filled
//!   during the break) starts with RISK standing: the opposite BEYOND close came before the fill.
//! - RISK_CLEARED is emitted only while RISK stands; BREAK_VOID keeps RISK (price stays on the far
//!   side of mid; the count reset is the checkpoint's business).
//! - After the pair fire the thesis is dead: later bars emit nothing (the campaign exits; a new
//!   direction is a new card and campaign, T52).
//!
//! Ablation arms (D-23, STRATEGY §10 EVID-00 ⑧ ⑨; [`ThesisPolicy`], default = the table above):
//! - ⑧ `ONE_BAR` (거부형 논지 2봉 → 1봉): in the rejection reading the first opposite BEYOND close
//!   (CLOSE_BREAK) is the pair fire (`THESIS{ACCEPT_AGAINST}`), instead of RISK + ACCEPT on close #2.
//!   The recipe grammar lists no CLOSE_BREAK death, so this arm reads its own death table.
//! - ⑨ `MID_ONE_CLOSE` (돌파형 ACCEPT 후 논지: 뒤집힌 구역 2봉 → mid 1종가): after the acceptance
//!   card's own ACCEPT, one sTF close back beyond the pinned `mid` (RB below, SX above) is the pair
//!   fire (`THESIS{BREAK_FAIL}`: back past mid is BREAK_FAIL's line). The LSM emits no event at a
//!   mid close, so the signal refers to the pinned track's last LevelEvent (decision).
use crypto_domain::campaign::ThesisDeath;
use crypto_domain::ids::CampaignId;
use crypto_domain::level::{ApproachSide, EpisodeGeom, LevelEvent, LevelEventKind, LsmPhase};
use crypto_domain::scenario::{CardKind, ScenarioCard};
use crypto_domain::symbol::Side;
use crypto_domain::trigger::{PinnedEpisode, ThesisSignal, ThesisSignalKind, TriggerEventKind};
use crypto_map::lsm::{LevelTrack, LsmContext, LsmError, PinnedBar, StfClose};
use crypto_map::lsm::{create_pinned_track, lsm_pinned_step};
use crypto_map::policy::LsmPolicy;
use serde::{Deserialize, Serialize};

use crate::recipe::grammar::pair_fire_predicates;
use crate::recipe::package::Predicate;

mod first_fill;
pub use first_fill::{
    FirstFillBreakFailProof, FirstFillHeldProof, apply_first_fill_break_fail, apply_first_fill_held,
};

/// Why a thesis step was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ThesisError {
    #[error("thesis input: {rule}")]
    Input { rule: &'static str },
    #[error(transparent)]
    Lsm(#[from] LsmError),
}

/// Pinned-geometry thesis of one campaign (checkpointed).
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PinnedThesis {
    pub campaign_id: CampaignId,
    pub card_kind: CardKind,
    pub pinned_episode: PinnedEpisode,
    /// Pinned geometry = the card's `pinned_geometry` (first-fill episode freeze).
    pub geom: EpisodeGeom,
    /// Pinned LSM track (`lsm_pinned_step` state).
    pub track: LevelTrack,
    /// Acceptance card (RB · SX): its own ACCEPT happened on the pinned level.
    pub own_accept_seen: bool,
    /// Anchor RISK standing (RISK seen, no RISK_CLEARED / pair fire yet).
    pub risk_active: bool,
    /// The pair fired: the thesis is dead.
    pub dead: bool,
    /// Last event of the pinned track (the reference of a ⑨ mid-close death).
    #[serde(default)]
    pub last_event: Option<LevelEvent>,
}

/// ⑧ rejection-reading death (D-23).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RejectionDeath {
    /// `ACCEPT_against` on BEYOND close #2 (`lsm.accept_bars` 2; default).
    AcceptAgainst,
    /// Ablation ⑧: the first opposite BEYOND close.
    OneBar,
}

/// ⑨ acceptance-card death after its own ACCEPT (D-23).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AcceptanceDeath {
    /// The flipped zone read as a rejection zone: two BEYOND closes back (default).
    FlippedZoneTwoCloses,
    /// Ablation ⑨: one sTF close back beyond the pinned mid.
    MidOneClose,
}

/// Thesis death variants (STRATEGY §12 PARAM-00 `thesis.*`; `# unverified initial` D-23 defaults).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ThesisPolicy {
    pub rejection: RejectionDeath,
    pub acceptance: AcceptanceDeath,
}

impl ThesisPolicy {
    pub const fn v3_initial() -> Self {
        Self {
            rejection: RejectionDeath::AcceptAgainst,
            acceptance: AcceptanceDeath::FlippedZoneTwoCloses,
        }
    }
}

/// One thesis signal and the pinned LevelEvent it refers to (`signal.level_event` = its key).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct ThesisEmission {
    pub signal: ThesisSignal,
    pub event: LevelEvent,
    /// `THESIS{…}` exit detail of a pair fire (MGMT-06); `None` for RISK / RISK_CLEARED.
    pub death: Option<ThesisDeath>,
}

/// Output of one thesis step.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ThesisStep {
    /// Every event of the pinned track in this step.
    pub pinned_events: Vec<LevelEvent>,
    pub signals: Vec<ThesisEmission>,
    /// BREAK_VOID on the pinned level: HOLD_CHECKPOINT now (L13, T55).
    pub checkpoint: Option<LevelEvent>,
}

const fn card_side(kind: CardKind) -> Side {
    match kind {
        CardKind::SB | CardKind::RB => Side::Long,
        CardKind::SX | CardKind::RF => Side::Short,
    }
}

/// Approach side of the card's own level test (OBS-04 역할: SB/SX at support = ABOVE).
const fn tested_side(kind: CardKind) -> ApproachSide {
    match kind {
        CardKind::SB | CardKind::SX => ApproachSide::Above,
        CardKind::RB | CardKind::RF => ApproachSide::Below,
    }
}

const fn is_acceptance(kind: CardKind) -> bool {
    matches!(kind, CardKind::RB | CardKind::SX)
}

/// The thesis of `campaign_id` at its first fill of `card`: the card's kind and its pinned
/// geometry (`ScenarioCard.pinned_geometry`, the first-fill episode freeze the card records) —
/// never a geometry chosen by the caller, so wiring cannot pin a different band. `live` = the live
/// track at the fill; it must be the card's track (`track_id`, sTF), and its approach side must fit
/// the card (support for SB · SX, resistance for RB · RF, flipped only for RB · SX after their
/// ACCEPT).
pub fn create_pinned_thesis(
    campaign_id: CampaignId,
    card: &ScenarioCard,
    live: &LevelTrack,
) -> Result<PinnedThesis, ThesisError> {
    let fail = |rule| Err(ThesisError::Input { rule });
    let Some(geom) = card.pinned_geometry else {
        return fail("the card has no pinned geometry (not bound to a TOUCH)");
    };
    let state = &live.state;
    if state.track_id != card.track_id || state.stf != card.scenario_tf {
        return fail("the live track is the card's track (track_id, sTF)");
    }
    let card_kind = card.kind;
    let own_accept_seen = state.a != tested_side(card_kind);
    if own_accept_seen && !is_acceptance(card_kind) {
        return fail("SB / SX test support (a = ABOVE), RB / RF resistance (a = BELOW)");
    }
    let rejection = !is_acceptance(card_kind) || own_accept_seen;
    Ok(PinnedThesis {
        campaign_id,
        card_kind,
        pinned_episode: PinnedEpisode {
            view_id: state.view_id,
            stf: state.stf,
            episode_id: state.episode_id,
        },
        geom,
        track: create_pinned_track(live, &geom),
        own_accept_seen,
        risk_active: rejection && state.phase == LsmPhase::BrokenProv,
        dead: false,
        last_event: None,
    })
}

/// One 1m bar or sTF close on the pinned thesis (module doc), default death table.
pub fn apply_thesis_bar(
    thesis: &PinnedThesis,
    bar: PinnedBar<'_>,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<(PinnedThesis, ThesisStep), ThesisError> {
    apply_thesis_bar_with(thesis, bar, ctx, policy, &ThesisPolicy::v3_initial())
}

/// [`apply_thesis_bar`] with the death variants of `thesis_policy` (module doc, ablation ⑧ ⑨).
pub fn apply_thesis_bar_with(
    thesis: &PinnedThesis,
    bar: PinnedBar<'_>,
    ctx: &LsmContext,
    policy: &LsmPolicy,
    thesis_policy: &ThesisPolicy,
) -> Result<(PinnedThesis, ThesisStep), ThesisError> {
    let mut next = thesis.clone();
    let mut step = ThesisStep::default();
    if thesis.dead {
        return Ok((next, step));
    }
    let (track, events) = lsm_pinned_step(&thesis.track, &thesis.geom, bar, ctx, policy)?;
    next.track = track;
    for event in &events {
        if next.dead {
            break;
        }
        if event.kind == LevelEventKind::BreakVoid {
            step.checkpoint = Some(*event);
        }
        if let Some(emission) = read_event(&mut next, event, thesis_policy) {
            step.signals.push(emission);
        }
        next.last_event = Some(*event);
    }
    if let Some(emission) = read_mid_close(&mut next, bar, thesis_policy) {
        step.signals.push(emission);
    }
    step.pinned_events = events;
    Ok((next, step))
}

/// ⑨ `MID_ONE_CLOSE`: an acceptance card after its own ACCEPT dies on an sTF close back beyond
/// the pinned mid (module doc).
fn read_mid_close(
    thesis: &mut PinnedThesis,
    bar: PinnedBar<'_>,
    thesis_policy: &ThesisPolicy,
) -> Option<ThesisEmission> {
    let PinnedBar::Close(StfClose::Closed { bar, .. }) = bar else {
        return None;
    };
    let armed = thesis_policy.acceptance == AcceptanceDeath::MidOneClose
        && is_acceptance(thesis.card_kind)
        && thesis.own_accept_seen
        && !thesis.dead;
    let back = match card_side(thesis.card_kind) {
        Side::Long => bar.close < thesis.geom.mid,
        Side::Short => bar.close > thesis.geom.mid,
    };
    let event = thesis.last_event.filter(|_| armed && back)?;
    thesis.risk_active = false;
    thesis.dead = true;
    Some(ThesisEmission {
        signal: ThesisSignal {
            campaign_id: thesis.campaign_id,
            kind: ThesisSignalKind::PairFired,
            level_event: event.idempotency_key(),
            pinned_episode: thesis.pinned_episode,
        },
        event,
        death: Some(ThesisDeath::BreakFail),
    })
}

/// SC-CORE reading of one pinned event; updates RISK / own-ACCEPT / death.
fn read_event(
    thesis: &mut PinnedThesis,
    event: &LevelEvent,
    thesis_policy: &ThesisPolicy,
) -> Option<ThesisEmission> {
    use LevelEventKind as K;
    let rejection = !is_acceptance(thesis.card_kind) || thesis.own_accept_seen;
    let one_bar = thesis_policy.rejection == RejectionDeath::OneBar;
    let mid_close = thesis_policy.acceptance == AcceptanceDeath::MidOneClose;
    let flipped = is_acceptance(thesis.card_kind) && thesis.own_accept_seen;
    let kind = match (rejection, event.kind) {
        // ⑨: after the own ACCEPT the flipped zone dies on the mid close only (`read_mid_close`).
        (true, _) if flipped && mid_close => return None,
        // ⑧: the first opposite BEYOND close is the pair fire (the arm's own death table).
        (true, K::CloseBreak) if one_bar && !flipped => {
            thesis.risk_active = false;
            thesis.dead = true;
            ThesisSignalKind::PairFired
        }
        (true, K::CloseBreak) => {
            thesis.risk_active = true;
            ThesisSignalKind::Risk
        }
        (true, K::BreakFail) if thesis.risk_active => {
            thesis.risk_active = false;
            ThesisSignalKind::RiskCleared
        }
        (false, K::Accept) => {
            thesis.own_accept_seen = true;
            return None;
        }
        (true, K::Accept) | (false, K::LevelHeld | K::BreakFail) => {
            if !pair_fire_predicates(thesis.card_kind).contains(&read_predicate(thesis, event)) {
                return None;
            }
            thesis.risk_active = false;
            thesis.dead = true;
            ThesisSignalKind::PairFired
        }
        _ => return None,
    };
    let death = match (kind, event.kind) {
        (ThesisSignalKind::PairFired, K::CloseBreak) => Some(ThesisDeath::AcceptAgainst),
        (ThesisSignalKind::PairFired, _) => read_death(card_side(thesis.card_kind), event),
        _ => None,
    };
    let signal = ThesisSignal {
        campaign_id: thesis.campaign_id,
        kind,
        level_event: event.idempotency_key(),
        pinned_episode: thesis.pinned_episode,
    };
    Some(ThesisEmission {
        signal,
        event: *event,
        death,
    })
}

/// The scenario-grammar predicate of a pinned event (ACCEPT(RETEST_HOLD) = the RETEST trigger).
fn read_predicate(thesis: &PinnedThesis, event: &LevelEvent) -> Predicate {
    if event.kind == LevelEventKind::Accept && event.retest_hold {
        Predicate::Trigger(match card_side(thesis.card_kind) {
            Side::Long => TriggerEventKind::RetestReject,
            Side::Short => TriggerEventKind::RetestHold,
        })
    } else {
        Predicate::LevelEvent(event.kind)
    }
}

/// `THESIS{…}` detail (MGMT-06): LEVEL_HELD = PAIR_HELD, BREAK_FAIL, ACCEPT = ACCEPT_AGAINST,
/// ACCEPT(RETEST_HOLD) = RETEST_REJECT (long) / RETEST_HOLD_AGAINST (short).
fn read_death(side: Side, event: &LevelEvent) -> Option<ThesisDeath> {
    match event.kind {
        LevelEventKind::LevelHeld => Some(ThesisDeath::PairHeld),
        LevelEventKind::BreakFail => Some(ThesisDeath::BreakFail),
        LevelEventKind::Accept if event.retest_hold => Some(match side {
            Side::Long => ThesisDeath::RetestReject,
            Side::Short => ThesisDeath::RetestHoldAgainst,
        }),
        LevelEventKind::Accept => Some(ThesisDeath::AcceptAgainst),
        _ => None,
    }
}
