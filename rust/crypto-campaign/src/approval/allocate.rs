//! Joint allocation `allocate` (STRATEGY §5 SC-CORE 「5심볼 동시 신호 배분」 · §8 RISK-00 2 · 3
//! 증거금 물리 한도 · RISK-02 · RISK-03; ARCHITECTURE §1-3 row `allocate`, called by runtime step ⑨;
//! T23 T73). No IO.
//!
//! Candidates are admitted greedily in (entry-score expected R descending, D-8 ⓐ engine v63;
//! `crypto_scenario::arbitrate::admission_key`) order under the
//! joint feasibility of the admitted set: the physical margin line `Σ isolated margin + Σ expected
//! fees ≤ Equity_snapshot` (`feasibility::assess_margin_capacity` over the committed and admitted
//! claims; loser → `CAPACITY_RANKED_OUT{rank, remaining margin}`) and the summed
//! same-symbol liquidation line supplied by the caller (loser → `LIQ_BEFORE_EMERGENCY`, T84).
//! Quantities are never shrunk to pass (RISK-02); margins add gross, whatever the net direction
//! (T23). The same candidates in any input order give the same allocation (T73).
//!
//! Decisions (canon silent):
//! - Greedy continues past a refused candidate: a later, smaller candidate that still fits is
//!   admitted ("키 순서로 탐욕 배분").
//! - Liquidation is checked before margin, so a candidate that is liquidation-infeasible is
//!   recorded as such whatever the remaining capacity.
//! - `rank` = 1-based position of the candidate in admission order within this call;
//!   `remaining_margin` = `Equity_snapshot − Σ committed claims` at its turn (`assess_margin_capacity`),
//!   reported exactly (negative when the book is already over).
//! - Ties of the admission key (two stages of one card in one call) break by
//!   `(campaign_id, layer_id, intent_hash)`; a full duplicate is refused as input error.
use crypto_domain::capital::{CapitalDenial, CapitalRequest, DenialReason};
use crypto_domain::ids::{CampaignId, Digest32, LayerId};
use crypto_domain::num::{Money, NumError, Qty};
use crypto_domain::scenario::ScenarioCard;
use crypto_scenario::arbitrate::{AdmissionKey, admission_key};

use crate::feasibility::{FeasibilityError, MarginClaim, assess_margin_capacity};

/// One sized request competing for capital; `qty` (`sizing::size_stage`) and the margin claim
/// (`feasibility::evaluate_feasibility` at `L*`) are never changed here.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AllocationCandidate {
    pub key: AdmissionKey,
    /// D-8 ⓐ (engine v63, 2026-10-14 pre-shadow review S-6): the stage's entry-score expected R
    /// (e8); a higher one is admitted first. `None` reads 0 (PYRAMID adds, unscored arms — all
    /// `None` is the admission-key order exactly).
    pub expected_r_e8: Option<i64>,
    pub request: CapitalRequest,
    pub qty: Qty,
    pub claim: MarginClaim,
}

impl AllocationCandidate {
    /// Candidate keyed by the card's admission key.
    pub fn for_card(
        card: &ScenarioCard,
        request: CapitalRequest,
        qty: Qty,
        claim: MarginClaim,
    ) -> AllocationCandidate {
        AllocationCandidate {
            key: admission_key(card),
            expected_r_e8: None,
            request,
            qty,
            claim,
        }
    }

    /// The candidate with the stage's entry-score expected R (D-8 ⓐ).
    pub fn with_expected_r(mut self, expected_r_e8: Option<i64>) -> AllocationCandidate {
        self.expected_r_e8 = expected_r_e8;
        self
    }

    fn order_key(
        &self,
    ) -> (
        std::cmp::Reverse<i64>,
        AdmissionKey,
        CampaignId,
        LayerId,
        Digest32,
    ) {
        (
            std::cmp::Reverse(self.expected_r_e8.unwrap_or(0)),
            self.key,
            self.request.campaign_id,
            self.request.layer_id,
            self.request.intent_hash,
        )
    }
}

/// Claims already committed (open campaigns and outstanding reservations) against
/// `Equity_snapshot` (RISK-00 3).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MarginBook {
    pub equity_snapshot: Money,
    pub committed: Vec<MarginClaim>,
}

/// Summed same-symbol liquidation feasibility (RISK-00 3 feasibility line, `feasibility::
/// liq_feasible` on the aggregate position). `admitted` = candidates admitted so far in this call.
pub trait JointLiquidation {
    fn is_joint_feasible(
        &self,
        admitted: &[&AllocationCandidate],
        candidate: &AllocationCandidate,
    ) -> bool;
}

impl<F> JointLiquidation for F
where
    F: Fn(&[&AllocationCandidate], &AllocationCandidate) -> bool,
{
    fn is_joint_feasible(
        &self,
        admitted: &[&AllocationCandidate],
        candidate: &AllocationCandidate,
    ) -> bool {
        self(admitted, candidate)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum AllocationVerdict {
    Admitted,
    Denied(DenialReason),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AllocationRow {
    /// 1-based admission order.
    pub rank: u32,
    pub candidate: AllocationCandidate,
    pub verdict: AllocationVerdict,
}

/// Rows in admission order and the committed claims after the call.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Allocation {
    pub rows: Vec<AllocationRow>,
    pub committed_after: Vec<MarginClaim>,
}

impl Allocation {
    pub fn admitted(&self) -> impl Iterator<Item = &AllocationCandidate> {
        self.rows
            .iter()
            .filter(|row| row.verdict == AllocationVerdict::Admitted)
            .map(|row| &row.candidate)
    }

    /// Why-not records of the refused candidates, in admission order.
    pub fn denials(&self) -> Vec<CapitalDenial> {
        self.rows
            .iter()
            .filter_map(|row| match &row.verdict {
                AllocationVerdict::Denied(reason) => Some(CapitalDenial {
                    campaign_id: row.candidate.request.campaign_id,
                    layer_id: row.candidate.request.layer_id,
                    intent_hash: row.candidate.request.intent_hash,
                    reason: *reason,
                }),
                AllocationVerdict::Admitted => None,
            })
            .collect()
    }
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum AllocationError {
    #[error("quantity must be positive, margin and fees not negative")]
    InvalidCandidate,
    #[error("two candidates share admission key, campaign, layer and intent")]
    DuplicateCandidate,
    #[error("more candidates than ranks")]
    TooManyCandidates,
    #[error(transparent)]
    Feasibility(#[from] FeasibilityError),
    #[error(transparent)]
    Num(#[from] NumError),
}

/// Greedy joint allocation in admission-key order (module doc).
pub fn allocate(
    mut candidates: Vec<AllocationCandidate>,
    margin: MarginBook,
    liquidation: &impl JointLiquidation,
) -> Result<Allocation, AllocationError> {
    for candidate in &candidates {
        let claim = candidate.claim;
        if candidate.qty.0 <= 0 || claim.margin.0 < 0 || claim.expected_fees.0 < 0 {
            return Err(AllocationError::InvalidCandidate);
        }
    }
    candidates.sort_by_key(AllocationCandidate::order_key);
    if candidates
        .windows(2)
        .any(|pair| pair[0].order_key() == pair[1].order_key())
    {
        return Err(AllocationError::DuplicateCandidate);
    }
    let mut committed = margin.committed;
    let mut verdicts: Vec<AllocationVerdict> = Vec::with_capacity(candidates.len());
    for (index, candidate) in candidates.iter().enumerate() {
        let admitted: Vec<&AllocationCandidate> = candidates[..index]
            .iter()
            .zip(&verdicts)
            .filter(|(_, verdict)| **verdict == AllocationVerdict::Admitted)
            .map(|(admitted, _)| admitted)
            .collect();
        let rank = u32::try_from(index + 1).map_err(|_| AllocationError::TooManyCandidates)?;
        let verdict = if !liquidation.is_joint_feasible(&admitted, candidate) {
            AllocationVerdict::Denied(DenialReason::LiqBeforeEmergency)
        } else {
            let capacity =
                assess_margin_capacity(margin.equity_snapshot, &committed, &candidate.claim)?;
            if capacity.fits {
                committed.push(candidate.claim);
                AllocationVerdict::Admitted
            } else {
                AllocationVerdict::Denied(DenialReason::CapacityRankedOut {
                    rank,
                    remaining_margin: capacity.remaining_margin,
                })
            }
        };
        verdicts.push(verdict);
    }
    let mut rows = Vec::with_capacity(candidates.len());
    for (index, (candidate, verdict)) in candidates.into_iter().zip(verdicts).enumerate() {
        let rank = u32::try_from(index + 1).map_err(|_| AllocationError::TooManyCandidates)?;
        rows.push(AllocationRow {
            rank,
            candidate,
            verdict,
        });
    }
    Ok(Allocation {
        rows,
        committed_after: committed,
    })
}
