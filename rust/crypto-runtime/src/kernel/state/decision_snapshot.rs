//! Decision owners at one completed cut. The outer checkpoint must bind these bytes to the
//! original ledger/artifacts and restore lanes/inputs before any new step or writer attachment.
mod orders;
mod validate;

use super::snapshot::{CampaignSnapshotLimits, CampaignStateSnapshot};
use super::*;
use crate::kernel::{KernelConfig, KernelError};
use crate::strategy_registry::RegistryOwnerSnapshot;
use crypto_campaign::approval::SpentIntentsSnapshot;
use crypto_campaign::protection_debt::ProtectionDebtBookSnapshot;
use crypto_domain::fingerprint::RunKey;
use crypto_domain::funding::FundingSource;
use crypto_scenario::trigger::{TriggerLedger, TriggerLedgerSnapshot};
use crypto_store::ledger::LedgerReader;
use serde::{Deserialize, Serialize};

pub use crate::kernel::funding::release::FundingReleaseReference;
pub use orders::{PendingExitSnapshot, StageOrderSnapshot, TacticalOrderSnapshot};

const SCHEMA: &str = "crypto.v3.DecisionStateSnapshot.v1";

fn refused(error: impl std::fmt::Display) -> KernelError {
    KernelError::Campaign(format!("decision snapshot: {error}"))
}

fn require(ok: bool, rule: &'static str) -> Result<(), KernelError> {
    if ok { Ok(()) } else { Err(refused(rule)) }
}

fn ordered_map<K: Ord, V>(values: Vec<(K, V)>) -> Result<BTreeMap<K, V>, KernelError> {
    require(
        values.windows(2).all(|w| w[0].0 < w[1].0),
        "unordered/duplicate owner key",
    )?;
    Ok(values.into_iter().collect())
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FillFactSnapshot {
    pub card_id: CardId,
    pub stage: EntryStage,
    pub at: Ts,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecisionStateSnapshot {
    pub schema: String,
    pub run_key: RunKey,
    pub captured_at: Ts,
    pub last_decision_at: Option<Ts>,
    pub authority: AuthorityState,
    pub package_registry: RegistryOwnerSnapshot,
    pub last_inbox_seq: Option<i64>,
    #[serde(default, skip_serializing_if = "crypto_store::retention::RetentionAuditCursor::is_origin")]
    pub retention_audit: crypto_store::retention::RetentionAuditCursor,
    pub capabilities: Vec<((Option<Symbol>, Capability), CapabilityState)>,
    pub campaigns: Vec<CampaignStateSnapshot>,
    pub orders: Vec<(Digest32, StageOrderSnapshot)>,
    pub exits: Vec<PendingExitSnapshot>,
    pub tactical: Vec<(CampaignId, TacticalOrderSnapshot)>,
    pub spent: SpentIntentsSnapshot,
    pub debt: ProtectionDebtBookSnapshot,
    pub trigger_ledgers: Vec<(Symbol, TriggerLedgerSnapshot)>,
    pub pending_fill_facts: Vec<(Symbol, Vec<FillFactSnapshot>)>,
    pub realized_closed: Money,
    pub fees_closed: Money,
    pub funding_closed: Money,
    pub funding_settled: Vec<(Symbol, Ts)>,
    pub funding_sources: Vec<(Symbol, FundingSource)>,
    pub funding_history: crate::kernel::FundingHistorySnapshot,
    pub funding_holds: Vec<(CampaignId, crate::kernel::funding::correction::FundingHold)>,
    pub terminal_pending: Vec<(Digest32, crate::kernel::takeover::PendingTerminalSource)>,
    pub protection_takeovers: Vec<(CampaignId, crate::kernel::takeover::ProtectionTakeover)>,
    pub opposite_holds: Vec<Symbol>,
    pub funding_releases: Vec<FundingReleaseReference>,
    /// v61 review #2 pending carries per card; absent while empty.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub pending_carry: Vec<(CardId, super::PendingCarry)>,
    /// v61 review #7b refusal episodes per card; absent while empty.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub arbitration_refused: Vec<(CardId, Ts)>,
    /// D-58 ② broken-level bans; absent while empty.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub level_bans: Vec<(
        crate::kernel::level_ban::LevelBanKey,
        crate::kernel::level_ban::LevelBan,
    )>,
    /// TERDIEN V3 breakout lane; absent before it primes (a restore without it primes again).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub breakout: Option<crate::kernel::breakout::BreakoutBook>,
}

impl DecisionState {
    pub fn capture_snapshot(
        &self,
        config: &KernelConfig,
        at: Ts,
        limits: CampaignSnapshotLimits,
    ) -> Result<DecisionStateSnapshot, KernelError> {
        require(
            self.last_decision_at
                .map_or(at == config.genesis_at, |last| last == at),
            "capture is not the decision cut",
        )?;
        Ok(DecisionStateSnapshot {
            schema: SCHEMA.into(),
            run_key: config.run_key,
            captured_at: at,
            last_decision_at: self.last_decision_at,
            authority: self.authority.clone(),
            package_registry: self
                .package_registry
                .capture_owner_snapshot(at)
                .map_err(refused)?,
            last_inbox_seq: self.last_inbox_seq,
            retention_audit: self.retention_audit,
            capabilities: self.capabilities.iter().map(|(k, v)| (*k, *v)).collect(),
            campaigns: self
                .campaigns
                .values()
                .map(|c| c.capture_snapshot(at, limits).map_err(refused))
                .collect::<Result<_, _>>()?,
            orders: self
                .orders
                .iter()
                .map(|(k, v)| {
                    let campaign = self
                        .campaigns
                        .get(&v.campaign_id)
                        .ok_or_else(|| refused("snapshot order campaign absent"))?;
                    Ok((*k, StageOrderSnapshot::capture(v, campaign, at)?))
                })
                .collect::<Result<_, KernelError>>()?,
            exits: self
                .exits
                .iter()
                .map(PendingExitSnapshot::capture)
                .collect(),
            tactical: self
                .tactical
                .iter()
                .map(|(k, v)| (*k, TacticalOrderSnapshot::capture(v)))
                .collect(),
            spent: self.spent.capture_snapshot(),
            debt: self.debt.capture_snapshot(),
            trigger_ledgers: self
                .trigger_ledgers
                .iter()
                .map(|(k, v)| (*k, v.capture_snapshot()))
                .collect(),
            pending_fill_facts: self
                .pending_fill_facts
                .iter()
                .map(|(s, facts)| {
                    (
                        *s,
                        facts
                            .iter()
                            .map(|f| FillFactSnapshot {
                                card_id: f.card_id,
                                stage: f.stage,
                                at: f.at,
                            })
                            .collect(),
                    )
                })
                .collect(),
            realized_closed: self.realized_closed,
            fees_closed: self.fees_closed,
            funding_closed: self.funding_closed,
            funding_settled: self.funding_settled.iter().map(|(k, v)| (*k, *v)).collect(),
            funding_sources: self
                .funding_sources
                .iter()
                .map(|(k, v)| (*k, v.clone()))
                .collect(),
            funding_history: self.funding_history.capture_snapshot(),
            funding_holds: self
                .funding_holds
                .iter()
                .map(|(k, v)| (*k, v.clone()))
                .collect(),
            terminal_pending: self
                .terminal_pending
                .iter()
                .map(|(k, v)| (*k, v.clone()))
                .collect(),
            protection_takeovers: self
                .protection_takeovers
                .iter()
                .map(|(k, v)| (*k, v.clone()))
                .collect(),
            opposite_holds: self.opposite_holds.iter().copied().collect(),
            funding_releases: self.capture_funding_release_references()?,
            level_bans: self.level_bans.capture_snapshot(),
            breakout: self.breakout.clone(),
            pending_carry: self
                .pending_carry
                .iter()
                .map(|(card, pending)| (*card, *pending))
                .collect(),
            arbitration_refused: self
                .arbitration_refused
                .iter()
                .map(|(card, since)| (*card, *since))
                .collect(),
        })
    }

    pub fn restore_snapshot_checked(
        s: DecisionStateSnapshot,
        config: &KernelConfig,
        at: Ts,
        limits: CampaignSnapshotLimits,
        original_ledger: Option<&LedgerReader>,
    ) -> Result<Self, KernelError> {
        require(
            s.schema == SCHEMA
                && s.run_key == config.run_key
                && s.captured_at == at
                && s.last_decision_at
                    .map_or(at == config.genesis_at, |last| last == at),
            "schema/run/cut differs",
        )?;
        validate::bounds(&s, at, limits)?;
        let package_registry = config
            .package_registry
            .restore_owner_snapshot_checked(s.package_registry, at)
            .map_err(refused)?;
        let owner_limits = crypto_campaign::snapshot::SnapshotLimits {
            max_entries: limits.max_entries,
        };
        let campaigns = ordered_map(
            s.campaigns
                .into_iter()
                .map(|c| {
                    Ok((
                        c.campaign_id,
                        CampaignState::restore_snapshot_checked(
                            c,
                            at,
                            &config.policies.protection,
                            limits,
                        )
                        .map_err(refused)?,
                    ))
                })
                .collect::<Result<_, KernelError>>()?,
        )?;
        let orders = ordered_map(
            s.orders
                .into_iter()
                .map(|(key, order)| Ok((key, order.restore(at, limits, &campaigns)?)))
                .collect::<Result<_, KernelError>>()?,
        )?;
        let mut restored = Self {
            authority: s.authority,
            package_registry,
            last_inbox_seq: s.last_inbox_seq,
            retention_audit: s.retention_audit,
            capabilities: ordered_map(s.capabilities)?,
            campaigns,
            orders,
            exits: s
                .exits
                .into_iter()
                .map(PendingExitSnapshot::restore)
                .collect(),
            tactical: ordered_map(
                s.tactical
                    .into_iter()
                    .map(|(key, t)| (key, t.restore()))
                    .collect(),
            )?,
            spent: SpentIntents::restore_snapshot_checked(s.spent, owner_limits)
                .map_err(refused)?,
            debt: ProtectionDebtBook::restore_snapshot_checked(s.debt, owner_limits)
                .map_err(refused)?,
            trigger_ledgers: ordered_map(
                s.trigger_ledgers
                    .into_iter()
                    .map(|(symbol, ledger)| {
                        Ok((
                            symbol,
                            TriggerLedger::restore_snapshot_checked(ledger, limits.max_entries)?,
                        ))
                    })
                    .collect::<Result<_, KernelError>>()?,
            )?,
            pending_fill_facts: ordered_map(
                s.pending_fill_facts
                    .into_iter()
                    .map(|(symbol, facts)| {
                        (
                            symbol,
                            facts
                                .into_iter()
                                .map(|f| FillFact {
                                    card_id: f.card_id,
                                    stage: f.stage,
                                    at: f.at,
                                })
                                .collect(),
                        )
                    })
                    .collect(),
            )?,
            realized_closed: s.realized_closed,
            fees_closed: s.fees_closed,
            funding_closed: s.funding_closed,
            funding_settled: ordered_map(s.funding_settled)?,
            funding_sources: ordered_map(s.funding_sources)?,
            funding_history: crate::kernel::FundingHistory::restore_snapshot_checked(
                s.funding_history,
                &config.run_key,
                at,
                limits.max_entries,
            )?,
            funding_holds: ordered_map(s.funding_holds)?,
            terminal_pending: ordered_map(s.terminal_pending)?,
            protection_takeovers: ordered_map(s.protection_takeovers)?,
            opposite_holds: s.opposite_holds.into_iter().collect(),
            pending_carry: ordered_map(s.pending_carry)?,
            arbitration_refused: ordered_map(s.arbitration_refused)?,
            level_bans: crate::kernel::level_ban::LevelBanBook::restore_snapshot_checked(
                s.level_bans,
                usize::try_from(config.policies.entry.level_ban_cap).unwrap_or(usize::MAX),
                at,
            )
            .map_err(refused)?,
            funding_releases: BTreeMap::new(),
            breakout: s.breakout,
            last_decision_at: s.last_decision_at,
        };
        validate::state(&restored, config, at)?;
        restored.restore_funding_release_references(s.funding_releases, original_ledger, config)?;
        Ok(restored)
    }
}
