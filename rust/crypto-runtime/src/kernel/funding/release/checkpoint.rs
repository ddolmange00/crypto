//! A staged release stores a ledger reference and digest, never a deserializable proof.
use super::*;
use crypto_domain::ids::{Digest32, canonical_digest};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingReleaseReference {
    pub campaign_id: CampaignId,
    pub known_at: Ts,
    pub physical_seq: u64,
    pub proof_digest: Digest32,
}

impl VerifiedFundingInterval {
    fn checkpoint_reference(&self) -> Result<FundingReleaseReference, KernelError> {
        let digest = canonical_digest(
            "crypto.v3.FundingReleaseCheckpoint.v1",
            &(
                self.campaign_id,
                self.known_at,
                self.through_seq,
                self.confirmed_boundary,
                self.floor,
                self.through,
                &self.hold,
                self.expected.capture_snapshot(),
                self.expected_budget.capture_snapshot(),
                self.reconstructed.capture_snapshot(),
                &self.sources,
                self.witness,
            ),
        )?;
        Ok(FundingReleaseReference {
            campaign_id: self.campaign_id,
            known_at: self.known_at,
            physical_seq: self.through_seq,
            proof_digest: digest,
        })
    }
}

impl DecisionState {
    pub(crate) fn capture_funding_release_references(
        &self,
    ) -> Result<Vec<FundingReleaseReference>, KernelError> {
        self.funding_releases
            .values()
            .map(VerifiedFundingInterval::checkpoint_reference)
            .collect()
    }

    /// Reconstruct every pending proof against its original physical fence, excluding later
    /// committed crash-prefix evidence. Apply only after all references match; no hold is released.
    pub(crate) fn restore_funding_release_references(
        &mut self,
        references: Vec<FundingReleaseReference>,
        reader: Option<&LedgerReader>,
        config: &KernelConfig,
    ) -> Result<(), KernelError> {
        let mut proofs = std::collections::BTreeMap::new();
        let mut prior = None;
        for reference in references {
            if prior.is_some_and(|id| id >= reference.campaign_id)
                || self.last_decision_at != Some(reference.known_at)
            {
                return Err(funding_error(
                    "release references unordered or capture cut differs",
                ));
            }
            prior = Some(reference.campaign_id);
            let reader =
                reader.ok_or_else(|| funding_error("release checkpoint needs original ledger"))?;
            let proof = VerifiedFundingInterval::read_bound(
                reader,
                self,
                reference.campaign_id,
                config,
                Some(reference.physical_seq),
            )?;
            if proof.checkpoint_reference()? != reference {
                return Err(funding_error(
                    "reconstructed release differs from original checkpoint proof",
                ));
            }
            proofs.insert(reference.campaign_id, proof);
        }
        self.funding_releases = proofs;
        Ok(())
    }
}
