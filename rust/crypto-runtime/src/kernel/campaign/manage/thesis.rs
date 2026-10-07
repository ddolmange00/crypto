//! Management: the pinned thesis of every open filled campaign (`super` module docs).
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::ids::CampaignId;
use crypto_domain::level::LevelEventKind;
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_map::lsm::{LsmContext, PinnedBar, RangeSource, StfClose};
use crypto_scenario::thesis::{
    FirstFillBreakFailProof, FirstFillHeldProof, PinnedThesis, ThesisEmission,
    apply_first_fill_break_fail, apply_first_fill_held, apply_thesis_bar_with,
    create_pinned_thesis,
};

use super::manage_error;
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::{CampaignState, DecisionState};
use crate::kernel::symbol::{SymbolLane, SymbolStepOut};

impl StepCampaign<'_> {
    /// Pins and steps the thesis of every open campaign of `lane` (module docs); returns the
    /// emissions per campaign.
    pub(crate) fn step_theses(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
    ) -> Result<Vec<(CampaignId, Vec<ThesisEmission>)>, KernelError> {
        let ids: Vec<CampaignId> = state
            .campaigns
            .values()
            .filter(|c| {
                c.symbol == lane.symbol()
                    && c.is_open()
                    && c.opened_at.is_some()
                    && !state.protection_takeovers.contains_key(&c.campaign_id)
                    && !state.opposite_holds.contains(&c.symbol)
            })
            .map(|c| c.campaign_id)
            .collect();
        let mut emissions = Vec::new();
        for campaign_id in ids {
            let Some(campaign) = state.campaigns.get_mut(&campaign_id) else {
                continue;
            };
            if campaign.thesis.is_none() {
                campaign.thesis = pin_thesis(lane, campaign);
                seed_package_predecessors(lane, campaign, self.at);
                let first_fill = first_fill_break_fail(
                    lane,
                    campaign,
                    out,
                    self.at,
                    &self.config.policies.thesis,
                )
                .map(|(thesis, step, prior)| (thesis, step, Some(prior)))
                .or_else(|| {
                    first_fill_held(
                        lane,
                        campaign,
                        out,
                        self.at,
                        &self.config.policies.lsm,
                        &self.config.policies.thesis,
                    )
                    .map(|(thesis, step)| (thesis, step, None))
                });
                if let Some((thesis, step, prior)) = first_fill {
                    if let Some(prior) = prior {
                        campaign.mgmt.package_close_break = Some(prior);
                    }
                    record_package_predecessor(campaign, &step, &thesis);
                    campaign.thesis = Some(thesis);
                    emissions.push((campaign_id, step.signals));
                }
                continue;
            }
            let signals = self.feed_thesis(lane, campaign, out)?;
            emissions.push((campaign_id, signals));
        }
        Ok(emissions)
    }

    fn feed_thesis(
        &self,
        lane: &SymbolLane<'_>,
        campaign: &mut CampaignState,
        out: &SymbolStepOut,
    ) -> Result<Vec<ThesisEmission>, KernelError> {
        let Some(mut thesis) = campaign.thesis.clone() else {
            return Ok(Vec::new());
        };
        let policies = &self.config.policies;
        let mut signals = Vec::new();
        for bar in &out.minutes {
            let ctx = LsmContext {
                tick: self.config.tick,
                available_at: bar.close_time()?,
            };
            let (next, step) = apply_thesis_bar_with(
                &thesis,
                PinnedBar::Intrabar(bar),
                &ctx,
                &policies.lsm,
                &policies.thesis,
            )
            .map_err(manage_error)?;
            thesis = next;
            record_package_predecessor(campaign, &step, &thesis);
            campaign.step_facts.break_void |= step.checkpoint.is_some();
            signals.extend(step.signals);
        }
        if out.closed_stfs.contains(&campaign.stf) {
            let close = build_stf_close(lane, campaign.stf, self.at)?;
            let ctx = LsmContext {
                tick: self.config.tick,
                available_at: self.at,
            };
            let (next, step) = apply_thesis_bar_with(
                &thesis,
                PinnedBar::Close(close),
                &ctx,
                &policies.lsm,
                &policies.thesis,
            )
            .map_err(manage_error)?;
            thesis = next;
            record_package_predecessor(campaign, &step, &thesis);
            campaign.step_facts.break_void |= step.checkpoint.is_some();
            signals.extend(step.signals);
        }
        campaign.thesis = Some(thesis);
        Ok(signals)
    }
}

fn record_package_predecessor(
    campaign: &mut CampaignState,
    step: &crypto_scenario::thesis::ThesisStep,
    thesis: &PinnedThesis,
) {
    if campaign
        .mgmt
        .package_break_void
        .is_some_and(|void| void.event.episode_id != thesis.track.state.episode_id)
    {
        campaign.mgmt.package_break_void = None;
    }
    if let Some(emission) = step.signals.iter().find(|emission| {
        emission.signal.kind == crypto_domain::trigger::ThesisSignalKind::PairFired
            && emission.death.is_some()
    }) {
        campaign.mgmt.package_thesis_death = Some(*emission);
    }
    for event in &step.pinned_events {
        match event.kind {
            LevelEventKind::Touch => campaign.mgmt.package_pinned_touch = Some(*event),
            LevelEventKind::CloseBreak => campaign.mgmt.package_close_break = Some(*event),
            LevelEventKind::BreakVoid => {
                campaign.mgmt.package_break_void = Some(
                    crypto_scenario::bundle::management_event_conditions::PinnedVoidProof {
                        event: *event,
                        close_break: campaign.mgmt.package_close_break,
                    },
                );
            }
            LevelEventKind::BreakFail | LevelEventKind::LevelLeave
                if step.signals.iter().all(|signal| signal.death.is_none()) =>
            {
                campaign.mgmt.package_close_break = None;
            }
            _ => {}
        }
    }
}

fn seed_package_predecessors(lane: &SymbolLane<'_>, c: &mut CampaignState, at: Ts) {
    let Some(thesis) = &c.thesis else {
        return;
    };
    // The pinned track is the live track at first fill. The approved card can retain an older
    // episode after HELD/new TOUCH; its touch must not seed a different first-fill episode.
    // Only retained actual events bind this state. A retention gap remains missing.
    for event in lane.read_track_events(c.card.track_id) {
        if event.available_at > at
            || event.stf != c.stf
            || event.gapped
            || event.view_id != thesis.pinned_episode.view_id
            || event.episode_id != thesis.track.state.episode_id
            || event.touch_id != thesis.track.state.touch_id
        {
            continue;
        }
        match event.kind {
            LevelEventKind::Touch => c.mgmt.package_pinned_touch = Some(event),
            LevelEventKind::CloseBreak => c.mgmt.package_close_break = Some(event),
            _ => {}
        }
    }
}

fn pin_thesis(lane: &SymbolLane<'_>, campaign: &CampaignState) -> Option<PinnedThesis> {
    let book = lane.book().read_card(campaign.card_id).ok()??;
    let lanes = lane.lanes();
    let track = lanes
        .iter()
        .find(|l| l.stf == campaign.stf)?
        .lsm
        .read_track(book.card.view_id)?;
    if book.card.pinned_geometry.is_some() {
        return create_pinned_thesis(campaign.campaign_id, book.card, track).ok();
    }
    // A SCOUT may fill before the next sTF book close applies its actual TOUCH. The book
    // then preserves the filled card's original revision; waiting for a rebind loses the thesis.
    // Use only the already-sized geometry and the retained TOUCH of the live first-fill track.
    let geom = track.state.geom?;
    let sized = campaign.geometry;
    if geom.lo != sized.lo
        || geom.hi != sized.hi
        || geom.mid != sized.mid
        || geom.eps != sized.eps
        || geom.a_f64.to_bits() != sized.a_f64.to_bits()
    {
        return None;
    }
    let opened = campaign.opened_at?;
    let touch = lane
        .read_track_events(book.card.track_id)
        .into_iter()
        .find(|event| {
            event.kind == LevelEventKind::Touch
                && !event.gapped
                && event.available_at <= opened
                && event.stf == campaign.stf
                && event.view_id == track.state.view_id
                && event.episode_id == track.state.episode_id
                && event.touch_id == track.state.touch_id
        })?;
    let mut fields = book.card.clone().into_fields();
    fields.pinned_geometry = Some(geom);
    fields.touch_id = touch.touch_id;
    fields.episode_id = touch.episode_id;
    // A projection for the existing thesis constructor, never a new book revision or approval.
    let bound = crypto_domain::scenario::ScenarioCard::try_from(fields).ok()?;
    create_pinned_thesis(campaign.campaign_id, &bound, track).ok()
}

/// Common R4 protection re-arm can precede R5. Keep the actual pair fire until campaign close;
/// this is the same bounded emission already remembered for package CAMPAIGN_CLOSE readings.
pub(super) fn read_pending_thesis_death(c: &CampaignState, at: Ts) -> Option<ThesisEmission> {
    let thesis = c.thesis.as_ref().filter(|thesis| thesis.dead)?;
    let death = c.mgmt.package_thesis_death?;
    let event = death.event;
    (death.death.is_some()
        && death.signal.kind == crypto_domain::trigger::ThesisSignalKind::PairFired
        && death.signal.campaign_id == c.campaign_id
        && death.signal.pinned_episode == thesis.pinned_episode
        && death.signal.level_event == event.idempotency_key()
        && event.track_id == thesis.track.state.track_id
        && event.view_id == thesis.pinned_episode.view_id
        && event.stf == c.stf
        && event.bar_ref.symbol == c.symbol
        && !event.gapped
        && event.available_at >= event.bar_ref.close_time
        && event.available_at <= at
        && c.opened_at
            .is_some_and(|opened| event.bar_ref.close_time >= opened))
    .then_some(death)
}

fn first_fill_break_fail(
    lane: &SymbolLane<'_>,
    c: &CampaignState,
    out: &SymbolStepOut,
    at: Ts,
    policy: &crypto_scenario::thesis::ThesisPolicy,
) -> Option<(
    PinnedThesis,
    crypto_scenario::thesis::ThesisStep,
    crypto_domain::level::LevelEvent,
)> {
    if c.opened_at != Some(at) || !out.closed_stfs.contains(&c.stf) {
        return None;
    }
    let thesis = c.thesis.as_ref()?;
    let event = out.events.iter().find(|event| {
        event.kind == LevelEventKind::BreakFail
            && event.track_id == c.card.track_id
            && event.view_id == thesis.pinned_episode.view_id
            && event.episode_id == thesis.track.state.episode_id
            && event.bar_ref.close_time == at
    })?;
    let prior = lane
        .read_track_events(c.card.track_id)
        .into_iter()
        .find(|prior| {
            prior.kind == LevelEventKind::CloseBreak
                && prior.episode_id.0.checked_add(1) == Some(event.episode_id.0)
                && prior.touch_id == event.touch_id
        })?;
    let lanes = lane.lanes();
    let live = lanes
        .iter()
        .find(|lane| lane.stf == c.stf)?
        .lsm
        .read_track(c.card.view_id)?;
    let read_bar = |reference: &crypto_domain::bar::BarRef| {
        // A predecessor's witness ends at its own confirmed close, never the later fill close.
        let confirmed_at = reference.close_time.min(at);
        lane.bar_book()
            .read_closed(c.stf, reference.open_time, confirmed_at)?
            .last()
            .filter(|bar| bar.open_time == reference.open_time)
    };
    let proof = FirstFillBreakFailProof {
        event,
        close_break: &prior,
        bar: read_bar(&event.bar_ref)?,
        break_bar: read_bar(&prior.bar_ref)?,
        live_geom: live.state.geom.as_ref()?,
        filled_at: at,
    };
    let (next, step) = apply_first_fill_break_fail(thesis, &proof, policy).ok()?;
    Some((next, step, prior))
}

fn first_fill_held(
    lane: &SymbolLane<'_>,
    c: &CampaignState,
    out: &SymbolStepOut,
    at: Ts,
    lsm_policy: &crypto_map::policy::LsmPolicy,
    thesis_policy: &crypto_scenario::thesis::ThesisPolicy,
) -> Option<(PinnedThesis, crypto_scenario::thesis::ThesisStep)> {
    if c.opened_at != Some(at) || !out.closed_stfs.contains(&c.stf) {
        return None;
    }
    let thesis = c.thesis.as_ref()?;
    let event = out.events.iter().find(|e| {
        e.kind == LevelEventKind::LevelHeld
            && e.track_id == c.card.track_id
            && e.view_id == thesis.pinned_episode.view_id
            && e.episode_id == thesis.track.state.episode_id
            && e.bar_ref.close_time == at
    })?;
    let lanes = lane.lanes();
    let live = lanes
        .iter()
        .find(|lane| lane.stf == c.stf)?
        .lsm
        .read_track(c.card.view_id)?;
    let bar = lane
        .bar_book()
        .read_closed(c.stf, event.bar_ref.open_time, at)?
        .last()?;
    let proof = FirstFillHeldProof {
        event,
        bar,
        live_geom: live.state.geom.as_ref()?,
        filled_at: at,
    };
    apply_first_fill_held(thesis, &proof, lsm_policy, thesis_policy).ok()
}

/// The sTF close of `stf` at `at`: the confirmed bar, or GAPPED.
fn build_stf_close<'s>(
    lane: &'s SymbolLane<'_>,
    stf: Tf,
    at: Ts,
) -> Result<StfClose<'s>, KernelError> {
    let open = stf.bar_open(Ts(at.0 - 1))?;
    let bars = lane.bar_book().read_closed(stf, open, at).unwrap_or(&[]);
    Ok(match bars.last().filter(|bar| bar.open_time == open) {
        Some(bar) => StfClose::Closed {
            bar,
            range_source: RangeSource::Intrabar,
        },
        None => StfClose::Gapped {
            bar_ref: BarRef::try_from(BarRefFields {
                symbol: lane.symbol(),
                tf: stf,
                open_time: open,
                close_time: at,
            })?,
        },
    })
}
