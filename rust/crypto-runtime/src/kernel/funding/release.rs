//! Explicit recovery input, read once from the verified original ledger, never from live quotes.
//! A proof is crate-internal, immutable and bound to the exact held campaign projection. The next normal
//! step appends corrections/release, cancels frozen increases and retains protection ownership.
use crypto_campaign::accounting::{CampaignLedger, LedgerFill};
use crypto_domain::funding::FundingSource;
use crypto_domain::ids::CampaignId;
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_store::ledger::LedgerReader;

use super::{correction, funding_error};
use crate::kernel::payload::{FillPayload, FundingSettledPayload};
use crate::kernel::state::DecisionState;
use crate::kernel::{KernelConfig, KernelError, StepWork};

mod checkpoint;
pub use checkpoint::FundingReleaseReference;

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct FundingReleasePayload {
    pub campaign_id: CampaignId,
    pub through_seq: u64,
    pub confirmed_boundary: crate::kernel::boundary::ConfirmedAccountingBoundary,
    pub hold: correction::FundingHold,
    pub stage_action: String,
}

#[derive(Debug, Clone)]
pub struct VerifiedFundingInterval {
    campaign_id: CampaignId,
    known_at: Ts,
    through_seq: u64,
    confirmed_boundary: crate::kernel::boundary::ConfirmedAccountingBoundary,
    floor: Ts,
    through: Option<Ts>,
    hold: correction::FundingHold,
    expected: CampaignLedger,
    expected_budget: crypto_campaign::reservation::CampaignBudget,
    reconstructed: CampaignLedger,
    sources: Vec<FundingSource>,
    witness: crypto_domain::shadow::ShadowFill,
}

impl DecisionState {
    /// Missing/conflicting evidence refuses only this recovery input; the existing hold and
    /// common protection remain active. No state changes until the entire proof is validated.
    pub fn restore_funding_interval(
        &mut self,
        reader: &LedgerReader,
        campaign_id: CampaignId,
        config: &KernelConfig,
    ) -> Result<bool, KernelError> {
        if !self.funding_holds.contains_key(&campaign_id) {
            return Ok(false);
        }
        let proof = VerifiedFundingInterval::read(reader, self, campaign_id, config)?;
        self.funding_releases.insert(campaign_id, proof);
        Ok(true)
    }
}

impl VerifiedFundingInterval {
    fn read(
        reader: &LedgerReader,
        state: &DecisionState,
        id: CampaignId,
        config: &KernelConfig,
    ) -> Result<Self, KernelError> {
        Self::read_bound(reader, state, id, config, None)
    }

    fn read_bound(
        reader: &LedgerReader,
        state: &DecisionState,
        id: CampaignId,
        config: &KernelConfig,
        physical_seq: Option<u64>,
    ) -> Result<Self, KernelError> {
        let known_at = state
            .last_decision_at
            .ok_or_else(|| funding_error("release barrier missing"))?;
        if reader.meta().genesis != config.run_key {
            return Err(funding_error("release interval belongs to another run"));
        }
        let (through_seq, confirmed_boundary) = match physical_seq {
            Some(seq) => {
                let (_, confirmed) = crate::kernel::boundary::AccountingBoundary::read_at(
                    reader,
                    seq,
                    config.run_key,
                )?;
                if confirmed.decision_at > known_at {
                    return Err(funding_error("release checkpoint boundary is future"));
                }
                (seq, confirmed)
            }
            None => {
                let (seq, _, confirmed) = crate::kernel::boundary::AccountingBoundary::read_latest(
                    reader,
                    config.run_key,
                    known_at,
                )?;
                (seq, confirmed)
            }
        };
        let hold = state
            .funding_holds
            .get(&id)
            .ok_or_else(|| funding_error("release hold missing"))?
            .clone();
        let c = state
            .campaigns
            .get(&id)
            .ok_or_else(|| funding_error("original campaign unavailable"))?;
        let mut reconstructed = CampaignLedger::open(id, c.side, config.policies.scenario.fees);
        let mut sources = Vec::new();
        let mut witness = None;
        let mut count = 0;
        let through = state.funding_settled.get(&c.symbol).copied();
        let mut last_source = None;
        let mut last_source_id = None;
        // Full committed prefix is streamed, not retained. Only this campaign's sources enter
        // the bounded proof; the existing ledger queue bound limits recovery assembly memory.
        for row in reader.rows_after(0) {
            let row = row.map_err(funding_error)?;
            if row.seq > through_seq {
                break;
            }
            if row.available_at > known_at {
                return Err(funding_error("release interval is future"));
            }
            if !matches!(row.kind, K::FillObserved | K::FundingSettled) {
                continue;
            }
            let bytes = match row.external_payload() {
                Some(reference) => reader
                    .read_external_payload(&reference)
                    .map_err(funding_error)?,
                None => row.payload.as_bytes().to_vec(),
            };
            if row.kind == K::FillObserved {
                let payload: FillPayload = serde_json::from_slice(&bytes).map_err(funding_error)?;
                if payload.campaign_id != id {
                    continue;
                }
                let original = payload
                    .accounting
                    .ok_or_else(|| funding_error("original fill allocation unavailable"))?;
                if original.pin != c.pin
                    || payload.side != c.side
                    || payload.symbol != c.symbol
                    || original.fill.filled_at > row.available_at
                    || original.fill.intent_hash.to_hex() != payload.intent_hash
                    || original.fill.qty.0 != payload.qty_e8
                    || original.fill.px.0 != payload.px_e8
                    || original.fill.filled_at.0 != payload.filled_at_us
                    || original.fill.fee.0.to_string() != payload.fee_e16
                {
                    return Err(funding_error("original fill identity differs"));
                }
                reconstructed
                    .record_fill(LedgerFill {
                        fill: &original.fill,
                        target: original.target,
                        liquidity: original.liquidity,
                        decision_mid: None,
                    })
                    .map_err(funding_error)?;
                witness = Some(original.fill);
            } else {
                let payload: FundingSettledPayload =
                    serde_json::from_slice(&bytes).map_err(funding_error)?;
                let source = payload.source;
                if source.symbol != c.symbol {
                    continue;
                }
                if source.run_key != config.run_key
                    || source.decided_at != row.available_at
                    || last_source.is_some_and(|last| source.settlement_at <= last)
                {
                    return Err(funding_error("original settlement identity/order differs"));
                }
                last_source = Some(source.settlement_at);
                last_source_id = Some(source.source_id);
                if source.settlement_at > config.genesis_at {
                    // The ledger below requires a mark only for changed exposure. An older
                    // zero-exposure selection with no mark does not hold this campaign forever.
                    sources.push(source);
                }
            }
            count += 1;
            if count > config.policies.ledger_queue.max_queued_rows {
                return Err(funding_error(
                    "original interval exceeds recovery assembly bound",
                ));
            }
        }
        if last_source != through
            || last_source_id != state.funding_sources.get(&c.symbol).map(|s| s.source_id)
        {
            return Err(funding_error("original settlement interval incomplete"));
        }
        let mut checked = c.ledger.clone();
        checked
            .restore_inventory_interval(&reconstructed)
            .map_err(funding_error)?;
        // Validate every correction and paid-cost adjustment BEFORE staging the release.
        let mut budget = c.budget.clone();
        for source in &sources {
            if let Some(delta) = checked
                .correct_funding_source(source)
                .map_err(funding_error)?
                && budget
                    .reconcile_funding_cost(source.source_id, delta.corrected_amount)
                    .map_err(funding_error)?
                    != delta.paid_cost_delta
            {
                return Err(funding_error("original funding cost differs"));
            }
        }
        Ok(Self {
            campaign_id: id,
            known_at,
            through_seq,
            confirmed_boundary,
            hold,
            floor: config.genesis_at,
            through,
            expected: c.ledger.clone(),
            expected_budget: c.budget.clone(),
            reconstructed,
            sources,
            witness: witness
                .ok_or_else(|| funding_error("original immutable fills unavailable"))?,
        })
    }
}

pub(crate) fn apply_verified_releases(
    state: &mut DecisionState,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for (id, proof) in std::mem::take(&mut state.funding_releases) {
        // An obsolete proof is an explicit continuing hold, never a step-level error.
        if proof.campaign_id != id
            || state.last_decision_at != Some(proof.known_at)
            || state.funding_holds.get(&id) != Some(&proof.hold)
            || state
                .campaigns
                .get(&id)
                .is_none_or(|c| c.ledger != proof.expected || c.budget != proof.expected_budget)
            || state.funding_settled.get(&proof.hold.symbol).copied() != proof.through
            || state.orders.values().any(|order| {
                order.campaign_id == id && order.consumed_fills != order.order.fills().len()
            })
        {
            continue;
        }
        let Some(campaign) = state.campaigns.get_mut(&id) else {
            continue;
        };
        campaign
            .ledger
            .restore_inventory_interval(&proof.reconstructed)
            .map_err(funding_error)?;
        correction::apply_inventory_corrections(
            state,
            id,
            &proof.witness,
            &proof.sources,
            at,
            work,
        )?;
        state.funding_holds.remove(&id);
        if let Some(through) = proof.through {
            state.funding_history.restore_verified(
                proof.hold.symbol,
                proof.floor,
                through,
                &proof.sources,
            );
        }
        // Cancel only this campaign's frozen stages. Other campaigns' orders stay intact;
        // their normal symbol gate resumes them once all holds and pending sources clear.
        crate::kernel::campaign::booking::cancel_reconciled_orders(state, id, at, work)?;
        work.push(
            K::FundingReconciliationReleased,
            at,
            &FundingReleasePayload {
                campaign_id: id,
                through_seq: proof.through_seq,
                confirmed_boundary: proof.confirmed_boundary,
                hold: proof.hold,
                stage_action: "CANCEL_RELEASED_CAMPAIGN_STAGES_KEEP_OTHER_CAMPAIGNS".into(),
            },
        )?;
        if state.campaigns[&id].inventory().0 == 0 {
            crate::kernel::campaign::booking::close_campaign(
                state,
                id,
                crypto_domain::campaign::ExitReason::Emergency,
                at,
                work,
            )?;
        }
    }
    Ok(())
}
