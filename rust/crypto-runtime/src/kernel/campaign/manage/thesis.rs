//! Management: the pinned thesis of every open filled campaign (`super` module docs).
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::ids::CampaignId;
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_map::lsm::{LsmContext, PinnedBar, RangeSource, StfClose};
use crypto_scenario::thesis::{
    PinnedThesis, ThesisEmission, apply_thesis_bar_with, create_pinned_thesis,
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
            .filter(|c| c.symbol == lane.symbol() && c.is_open() && c.opened_at.is_some())
            .map(|c| c.campaign_id)
            .collect();
        let mut emissions = Vec::new();
        for campaign_id in ids {
            let Some(campaign) = state.campaigns.get_mut(&campaign_id) else {
                continue;
            };
            if campaign.thesis.is_none() {
                campaign.thesis = pin_thesis(lane, campaign);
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
            campaign.step_facts.break_void |= step.checkpoint.is_some();
            signals.extend(step.signals);
        }
        campaign.thesis = Some(thesis);
        Ok(signals)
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
    create_pinned_thesis(campaign.campaign_id, book.card, track).ok()
}

/// The sTF close of `stf` at `at`: the confirmed bar, or GAPPED.
fn build_stf_close<'s>(
    lane: &SymbolLane<'s>,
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
