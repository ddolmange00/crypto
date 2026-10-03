//! Original campaign ownership needed to interpret a removed order. Not a full-state checkpoint.
use crypto_domain::campaign::{CampaignPin, ExitReason};
use crypto_domain::ids::{CampaignId, Revision, ViewId};
use crypto_domain::level::EpisodeGeom;
use crypto_domain::num::{Money, Px, Rate, Ts};
use crypto_domain::scenario::{EntryStage, ScenarioCard, ZoneBand};
use crypto_domain::shadow::{ProtectionState, StopLine};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Rank};
use serde::{Deserialize, Serialize};

use crate::kernel::state::CampaignState;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CampaignOrderOrigin {
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub side: Side,
    pub stf: Tf,
    pub alignment: Alignment,
    pub rank: Rank,
    pub entry_view: ViewId,
    pub pin: CampaignPin,
    pub current_management_scenario_revision: Revision,
    pub card: ScenarioCard,
    pub geometry: EpisodeGeom,
    pub target: Option<(ViewId, ZoneBand, Px)>,
    pub planned: Vec<EntryStage>,
    pub r0_plan: Money,
    pub runner_fraction: [Rate; 3],
    pub opened_at: Option<Ts>,
    pub closed: Option<ExitReason>,
    pub protection: Option<ProtectionState>,
    /// Known scheduled tightening, distinct from a future market observation.
    pub pending_stop: Option<(Px, u64, Ts)>,
    /// Includes a known next-boundary rearm; effective time is not an observation time.
    pub stop_lines: Vec<(Ts, StopLine)>,
    pub leverage: u32,
}

impl CampaignOrderOrigin {
    pub(super) fn capture(c: &CampaignState) -> Self {
        Self {
            campaign_id: c.campaign_id,
            symbol: c.symbol,
            side: c.side,
            stf: c.stf,
            alignment: c.alignment,
            rank: c.rank,
            entry_view: c.entry_view,
            pin: c.pin.clone(),
            current_management_scenario_revision: c.current_management_scenario_revision,
            card: c.card.clone(),
            geometry: c.geometry,
            target: c.target.map(|t| (t.view_id, t.zone, t.eps)),
            planned: c.planned.clone(),
            r0_plan: c.r0_plan,
            runner_fraction: [
                c.runner_fraction.with,
                c.runner_fraction.neutral,
                c.runner_fraction.against,
            ],
            opened_at: c.opened_at,
            closed: c.closed,
            protection: c.protection,
            pending_stop: c
                .pending_stop
                .map(|s| (s.px, s.expected_version, s.effective_from)),
            stop_lines: c
                .stop_lines
                .iter()
                .map(|s| (s.effective_from, s.line))
                .collect(),
            leverage: c.mgmt.leverage,
        }
    }
}
