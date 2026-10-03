//! Adapts actual target LSM events for package proofs; common management keeps its own mapping.
use crypto_campaign::manage::{StfBar, orient_t_event};
use crypto_domain::ids::CampaignId;
use crypto_domain::level::LevelEventKind;
use crypto_scenario::bundle::management_event_conditions::{TargetAxisProof, TargetEventProof};

use super::{StepCampaign, manage_error, map_t_event};
use crate::kernel::KernelError;
use crate::kernel::state::DecisionState;
use crate::kernel::symbol::{SymbolLane, SymbolStepOut};

impl StepCampaign<'_> {
    pub(super) fn record_package_target_events(
        &self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
        campaign_id: CampaignId,
    ) -> Result<(), KernelError> {
        let c = state
            .campaigns
            .get_mut(&campaign_id)
            .ok_or_else(|| manage_error("target campaign"))?;
        let Some(target) = c.target else {
            c.mgmt.package_target = None;
            return Ok(());
        };
        if c.mgmt
            .package_target
            .is_some_and(|old| old.view_id != target.view_id || old.zone != target.zone)
        {
            c.mgmt.package_target = None;
        }
        let lanes = lane.lanes();
        let observed = lanes
            .iter()
            .find(|lane| lane.stf == c.stf)
            .and_then(|lane| {
                let view = lane.views?.read_view(target.view_id)?;
                // A rolling view ID must not silently supply a different target band.
                if view.view.lo != target.zone.lo || view.view.hi != target.zone.hi {
                    return None;
                }
                let track = lane.lsm.read_track(target.view_id)?;
                let at = lane.trend?.available_at;
                (track.progress.last_stf_close == Some(at) && at <= self.at)
                    .then_some((track.state.track_id, at))
            });
        let Some((track_id, observed_at)) = observed else {
            if let Some(proof) = &mut c.mgmt.package_target {
                proof.observed_at = None;
            }
            return Ok(());
        };
        let same = c.mgmt.package_target.is_some_and(|old| {
            old.track_id == track_id && old.view_id == target.view_id && old.zone == target.zone
        });
        let mut proof = c
            .mgmt
            .package_target
            .filter(|_| same)
            .unwrap_or(TargetAxisProof {
                view_id: target.view_id,
                track_id,
                zone: target.zone,
                observed_at: Some(observed_at),
                close_break: None,
                accepted: None,
                event: None,
            });
        proof.observed_at = Some(observed_at);
        // Seed only when the target/track is first bound. Later steps consume the existing
        // producer's new emissions; no full history scan or provider calculation per minute.
        let seed = (!same).then(|| lane.read_track_events(track_id));
        let events = seed.as_deref().unwrap_or(&out.events);
        for event in events.iter().filter(|event| {
            event.track_id == track_id
                && event.view_id == target.view_id
                && event.stf == c.stf
                && event.available_at <= self.at
        }) {
            let bar = lane
                .bar_book()
                .read_closed(c.stf, event.bar_ref.open_time, self.at)
                .and_then(|bars| bars.first())
                .filter(|bar| bar.close_time().ok() == Some(event.bar_ref.close_time))
                .map(|bar| StfBar {
                    high: bar.high,
                    low: bar.low,
                    close: bar.close,
                });
            // A held retouch after role flip is L06, while common management deliberately
            // treats it as REJECT. Package RETEST proofs reuse that actual close and the
            // preceding ACCEPT without changing the common runner/protection action.
            let package_event = if event.kind == LevelEventKind::LevelHeld {
                crypto_domain::campaign::TEvent::RetestHold
            } else {
                map_t_event(event)
            };
            let oriented = orient_t_event(c.side, package_event, bar, target.zone);
            let predecessor = match oriented {
                crypto_domain::campaign::TEvent::Accept => proof.close_break,
                crypto_domain::campaign::TEvent::RetestHold => proof.accepted,
                _ => None,
            };
            if event.kind == LevelEventKind::Touch || event.kind == LevelEventKind::BreakFail {
                proof.close_break = None;
            }
            if oriented == crypto_domain::campaign::TEvent::CloseBreak && !event.gapped {
                proof.close_break = Some(*event);
            }
            if oriented == crypto_domain::campaign::TEvent::Accept && !event.gapped {
                proof.accepted = Some(*event);
            }
            // NEXT_STF_CLOSE retains the confirmed event through subsequent intrabar touches.
            // ROLE_FLIP is metadata emitted after ACCEPT; it must not erase that event either.
            if event.bar_ref.tf == c.stf
                && map_t_event(event) != crypto_domain::campaign::TEvent::None
            {
                proof.event = Some(TargetEventProof {
                    event: *event,
                    oriented,
                    predecessor,
                });
            }
        }
        c.mgmt.package_target = Some(proof);
        Ok(())
    }
}
