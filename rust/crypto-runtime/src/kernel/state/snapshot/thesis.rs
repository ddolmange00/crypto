use super::*;
use crypto_domain::level::LevelEvent;
use crypto_domain::scenario::CardKind;
use crypto_domain::trigger::PinnedEpisode;
use crypto_map::lsm::LevelTrackSnapshot;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PinnedThesisSnapshot {
    pub campaign_id: CampaignId,
    pub card_kind: CardKind,
    pub pinned_episode: PinnedEpisode,
    pub geom: EpisodeGeomSnapshot,
    pub track: LevelTrackSnapshot,
    pub own_accept_seen: bool,
    pub risk_active: bool,
    pub dead: bool,
    pub last_event: Option<LevelEvent>,
}

impl PinnedThesisSnapshot {
    pub(super) fn capture(t: &PinnedThesis) -> Self {
        Self {
            campaign_id: t.campaign_id,
            card_kind: t.card_kind,
            pinned_episode: t.pinned_episode,
            geom: EpisodeGeomSnapshot::capture(&t.geom),
            track: LevelTrackSnapshot::capture(&t.track),
            own_accept_seen: t.own_accept_seen,
            risk_active: t.risk_active,
            dead: t.dead,
            last_event: t.last_event,
        }
    }

    pub(super) fn restore_checked(
        self,
        at: Ts,
        max_entries: usize,
    ) -> Result<PinnedThesis, CampaignSnapshotError> {
        Ok(PinnedThesis {
            campaign_id: self.campaign_id,
            card_kind: self.card_kind,
            pinned_episode: self.pinned_episode,
            geom: self.geom.restore_checked().map_err(invalid)?,
            track: self
                .track
                .restore_checked(at, max_entries)
                .map_err(invalid)?,
            own_accept_seen: self.own_accept_seen,
            risk_active: self.risk_active,
            dead: self.dead,
            last_event: self.last_event,
        })
    }
}
