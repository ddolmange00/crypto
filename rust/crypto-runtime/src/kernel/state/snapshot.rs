//! Entire campaign owner, including the entry pin and management memory. This is not an
//! authority certificate: the full checkpoint reader must first verify artifact bytes, run,
//! frozen config/package identities and the confirmed ledger boundary. Remaining decision and
//! lane owners must be restored at the same cut before stepping the kernel.
mod management;
mod thesis;
mod validate;

use super::*;
use crypto_campaign::accounting::CampaignLedgerSnapshot;
use crypto_campaign::reservation::CampaignBudgetSnapshot;
use crypto_domain::snapshot::{EpisodeGeomSnapshot, ScenarioCardSnapshot};
use crypto_shadow::protection::{
    ProtectionBookSnapshot, ProtectionPolicy, ProtectionSnapshotLimits, StopLineAtSnapshot,
};
use serde::{Deserialize, Serialize};

pub use management::ManagementSnapshot;
pub use thesis::PinnedThesisSnapshot;

pub const CAMPAIGN_SNAPSHOT_SCHEMA: &str = "crypto.v3.CampaignStateSnapshot.v1";

/// Per-owner allocation limits, independent of retention/disk quotas. The enclosing artifact
/// reader also bounds encoded bytes before decoding (these checks run after deserialization).
#[derive(Debug, Clone, Copy)]
pub struct CampaignSnapshotLimits {
    pub max_entries: usize,
    pub max_string_bytes: usize,
    pub protection: ProtectionSnapshotLimits,
}

#[derive(Debug, thiserror::Error)]
#[error("campaign snapshot: {0}")]
pub struct CampaignSnapshotError(String);

fn invalid(error: impl std::fmt::Display) -> CampaignSnapshotError {
    CampaignSnapshotError(error.to_string())
}

fn require(ok: bool, rule: &'static str) -> Result<(), CampaignSnapshotError> {
    if ok { Ok(()) } else { Err(invalid(rule)) }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TargetPinSnapshot {
    pub view_id: ViewId,
    pub zone: ZoneBand,
    pub eps: Px,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PendingStopSnapshot {
    pub px: Px,
    pub expected_version: u64,
    pub effective_from: Ts,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StepFactsSnapshot {
    pub layer_filled: bool,
    pub realtime_stop_filled: bool,
    pub unfilled_protection_breach: bool,
    pub tactical_filled: Qty,
    pub break_void: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarginClaimSnapshot {
    pub margin: Money,
    pub expected_fees: Money,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CampaignStateSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub campaign_id: CampaignId,
    pub card_id: CardId,
    pub symbol: Symbol,
    pub side: Side,
    pub stf: Tf,
    pub alignment: Alignment,
    pub rank: Rank,
    pub entry_view: ViewId,
    pub pin: CampaignPin,
    pub current_management_scenario_revision: crypto_domain::ids::Revision,
    pub planned: Vec<EntryStage>,
    pub r0_plan: Money,
    pub budget: CampaignBudgetSnapshot,
    pub ledger: CampaignLedgerSnapshot,
    pub geometry: EpisodeGeomSnapshot,
    pub target: Option<TargetPinSnapshot>,
    pub runner_fraction: [crypto_domain::num::Rate; 3],
    pub opened_at: Option<Ts>,
    pub protection: Option<ProtectionState>,
    /// ⚠-4: absent while PROTECTED.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unprotected_since: Option<Ts>,
    pub protection_book: Option<ProtectionBookSnapshot>,
    pub pending_stop: Option<PendingStopSnapshot>,
    pub thesis: Option<PinnedThesisSnapshot>,
    pub htf_latch: bool,
    pub stages_filled: Vec<EntryStage>,
    pub next_reservation: u64,
    pub closed: Option<ExitReason>,
    pub step_facts: StepFactsSnapshot,
    pub claims: Vec<MarginClaimSnapshot>,
    #[serde(default)]
    pub margin_sources: Option<crate::kernel::commitment::GrantedMarginBook>,
    pub stop_lines: Vec<StopLineAtSnapshot>,
    pub fill_unmanaged: bool,
    pub closure_reported: bool,
    pub mgmt: ManagementSnapshot,
    pub card: ScenarioCardSnapshot,
}

impl CampaignState {
    pub fn capture_snapshot(
        &self,
        at: Ts,
        limits: CampaignSnapshotLimits,
    ) -> Result<CampaignStateSnapshot, CampaignSnapshotError> {
        let protection_book = self
            .protection_book
            .as_ref()
            .map(|book| book.capture_snapshot(at, limits.protection))
            .transpose()
            .map_err(invalid)?;
        Ok(CampaignStateSnapshot {
            schema: CAMPAIGN_SNAPSHOT_SCHEMA.into(),
            captured_at: at,
            campaign_id: self.campaign_id,
            card_id: self.card_id,
            symbol: self.symbol,
            side: self.side,
            stf: self.stf,
            alignment: self.alignment,
            rank: self.rank,
            entry_view: self.entry_view,
            pin: self.pin.clone(),
            current_management_scenario_revision: self.current_management_scenario_revision,
            planned: self.planned.clone(),
            r0_plan: self.r0_plan,
            budget: self.budget.capture_snapshot(),
            ledger: self.ledger.capture_snapshot(),
            geometry: EpisodeGeomSnapshot::capture(&self.geometry),
            target: self.target.map(|t| TargetPinSnapshot {
                view_id: t.view_id,
                zone: t.zone,
                eps: t.eps,
            }),
            runner_fraction: [
                self.runner_fraction.with,
                self.runner_fraction.neutral,
                self.runner_fraction.against,
            ],
            opened_at: self.opened_at,
            protection: self.protection,
            unprotected_since: self.unprotected_since,
            protection_book,
            pending_stop: self.pending_stop.map(|s| PendingStopSnapshot {
                px: s.px,
                expected_version: s.expected_version,
                effective_from: s.effective_from,
            }),
            thesis: self.thesis.as_ref().map(PinnedThesisSnapshot::capture),
            htf_latch: self.htf_latch,
            stages_filled: self.stages_filled.iter().copied().collect(),
            next_reservation: self.next_reservation,
            closed: self.closed,
            step_facts: StepFactsSnapshot {
                layer_filled: self.step_facts.layer_filled,
                realtime_stop_filled: self.step_facts.realtime_stop_filled,
                unfilled_protection_breach: self.step_facts.unfilled_protection_breach,
                tactical_filled: self.step_facts.tactical_filled,
                break_void: self.step_facts.break_void,
            },
            claims: self
                .claims
                .iter()
                .map(|c| MarginClaimSnapshot {
                    margin: c.margin,
                    expected_fees: c.expected_fees,
                })
                .collect(),
            margin_sources: self.margin_sources.clone(),
            stop_lines: self
                .stop_lines
                .iter()
                .map(|line| StopLineAtSnapshot {
                    effective_from: line.effective_from,
                    line: line.line,
                })
                .collect(),
            fill_unmanaged: self.fill_unmanaged,
            closure_reported: self.closure_reported,
            mgmt: ManagementSnapshot::capture(&self.mgmt),
            card: ScenarioCardSnapshot::capture(&self.card),
        })
    }

    pub fn restore_snapshot_checked(
        s: CampaignStateSnapshot,
        at: Ts,
        protection_policy: &ProtectionPolicy,
        limits: CampaignSnapshotLimits,
    ) -> Result<Self, CampaignSnapshotError> {
        require(
            s.schema == CAMPAIGN_SNAPSHOT_SCHEMA && s.captured_at == at,
            "schema or capture cut differs",
        )?;
        validate::snapshot(&s, at, limits)?;
        let owner_limits = crypto_campaign::snapshot::SnapshotLimits {
            max_entries: limits.max_entries,
        };
        let ledger =
            CampaignLedger::restore_snapshot_checked(s.ledger, owner_limits).map_err(invalid)?;
        let budget =
            CampaignBudget::restore_snapshot_checked(s.budget, owner_limits).map_err(invalid)?;
        let stop_lines: Vec<_> = s
            .stop_lines
            .into_iter()
            .map(|line| StopLineAt {
                effective_from: line.effective_from,
                line: line.line,
            })
            .collect();
        let protection_book = match (s.protection_book, s.protection.as_ref()) {
            (None, None) => None,
            (Some(book), Some(state)) => Some(
                ProtectionBook::restore_snapshot_checked(
                    book,
                    state,
                    &stop_lines,
                    at,
                    protection_policy,
                    limits.protection,
                )
                .map_err(invalid)?,
            ),
            _ => {
                return Err(invalid(
                    "protection state and book must be restored together",
                ));
            }
        };
        let card = s
            .card
            .restore_checked_with_limits(crypto_domain::snapshot::SnapshotLimits {
                max_entries: limits.max_entries,
                max_string_bytes: limits.max_string_bytes,
            })
            .map_err(invalid)?;
        let restored = Self {
            campaign_id: s.campaign_id,
            card_id: s.card_id,
            symbol: s.symbol,
            side: s.side,
            stf: s.stf,
            alignment: s.alignment,
            rank: s.rank,
            entry_view: s.entry_view,
            pin: s.pin,
            current_management_scenario_revision: s.current_management_scenario_revision,
            planned: s.planned,
            r0_plan: s.r0_plan,
            budget,
            ledger,
            geometry: s.geometry.restore_checked().map_err(invalid)?,
            target: s.target.map(|t| TargetPin {
                view_id: t.view_id,
                zone: t.zone,
                eps: t.eps,
            }),
            runner_fraction: AlignmentTable {
                with: s.runner_fraction[0],
                neutral: s.runner_fraction[1],
                against: s.runner_fraction[2],
            },
            opened_at: s.opened_at,
            protection: s.protection,
            unprotected_since: s.unprotected_since,
            protection_book,
            pending_stop: s.pending_stop.map(|s| PendingRealtimeStop {
                px: s.px,
                expected_version: s.expected_version,
                effective_from: s.effective_from,
            }),
            thesis: s
                .thesis
                .map(|t| t.restore_checked(at, limits.max_entries))
                .transpose()?,
            htf_latch: s.htf_latch,
            stages_filled: s.stages_filled.into_iter().collect(),
            next_reservation: s.next_reservation,
            closed: s.closed,
            step_facts: CampaignStepFacts {
                layer_filled: s.step_facts.layer_filled,
                realtime_stop_filled: s.step_facts.realtime_stop_filled,
                unfilled_protection_breach: s.step_facts.unfilled_protection_breach,
                tactical_filled: s.step_facts.tactical_filled,
                break_void: s.step_facts.break_void,
            },
            claims: s
                .claims
                .into_iter()
                .map(|c| crypto_campaign::feasibility::MarginClaim {
                    margin: c.margin,
                    expected_fees: c.expected_fees,
                })
                .collect(),
            margin_sources: s.margin_sources,
            stop_lines,
            fill_unmanaged: s.fill_unmanaged,
            closure_reported: s.closure_reported,
            mgmt: s.mgmt.restore_checked(limits)?,
            card,
        };
        validate::campaign(&restored, at)?;
        Ok(restored)
    }
}
