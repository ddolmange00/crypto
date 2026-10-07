//! Protection debt (PLAN I29 C60-07; STRATEGY §5 SC-CORE "단계 체결마다 보호 의무가 생기고" ·
//! §9 EXEC-00 보호 "최초·추가의 실제 체결량마다 보호 의무가 생긴다 … 보호 미정합 상태에서는 새 위험
//! 증가를 막고 정합·정리 경로를 우선한다" · §15 D19 · D43 · D83; ARCHITECTURE §1 row 5
//! "protection debt"). No IO.
//!
//! Every filled quantity owes an armed, acknowledged realtime protection line `E_rt` (reduce-only).
//! The debt of a campaign is `inventory − acknowledged coverage`; while any debt is open, new risk
//! (BUILD stage, PYRAMID) is refused ([`ProtectionDebtBook::evaluate_risk_increase`]). Reductions
//! are never gated here: [`ProtectionDebtBook::record_reduce_fill`] always applies.
//!
//! Decisions (canon silent):
//! - Coverage credit follows D19 (Arm A `execution/protection.py`): only an acknowledged stop
//!   counts, and never above the inventory held at the acknowledgement (credit is not pre-paid: a
//!   later fill owes protection until a new acknowledgement covers it); a cancelled stop loses its
//!   credit; a stop fill ([`ProtectionDebtBook::record_protection_fill`]) consumes credit by its
//!   quantity together with the inventory, while a voluntary reduce-only exit
//!   ([`ProtectionDebtBook::record_reduce_fill`]) leaves the resting stop quantity in place. `S_close`
//!   is not part of the obligation: it does not exist before the first structural ratchet
//!   (MGMT-05), so the obligation is the `E_rt` line.
//! - Any open campaign debt blocks every new risk increase, not only the indebted campaign's: the
//!   Arm A gate this ports (D83, golden `add_risk_gate` case `protection_debt`) reads the portfolio
//!   total `protection_debt_quantity`, and EXEC-00 speaks of the 보호 미정합 state as a whole.
//! - `since` is the first instant of the current uncovered stretch. The R4 five-minute rule (D43:
//!   re-arm under 5 minutes, reduce-only EXIT after) reads it in `manage` (C70-01); nothing here
//!   exits on time.
//! - A campaign whose inventory returns to zero leaves the book (no inventory, no obligation).
mod snapshot;
pub use snapshot::{ProtectionCoverageSnapshot, ProtectionDebtBookSnapshot};

use std::collections::BTreeMap;

use crypto_domain::ids::CampaignId;
use crypto_domain::num::{NumError, Qty, Ts};

/// Misuse of the book (inconsistent facts), never a trading refusal.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ProtectionDebtError {
    /// A fill quantity `<= 0` or a negative coverage quantity.
    #[error("quantity out of range")]
    NotPositive,
    #[error("campaign {campaign_id:?} reduces {qty:?} but holds {inventory:?}")]
    ReduceExceedsInventory {
        campaign_id: CampaignId,
        qty: Qty,
        inventory: Qty,
    },
    #[error(transparent)]
    Num(#[from] NumError),
}

/// Uncovered inventory of one campaign.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectionDebt {
    pub campaign_id: CampaignId,
    pub unprotected_qty: Qty,
    /// Start of the current uncovered stretch (read by MGMT-01 R4).
    pub since: Ts,
}

/// New risk refused while protection debt is open; lists every open debt (why-not record).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("protection debt open on {} campaign(s)", debts.len())]
pub struct ProtectionDebtBlock {
    pub debts: Vec<ProtectionDebt>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
struct Coverage {
    inventory: Qty,
    covered: Qty,
    debt_since: Option<Ts>,
}

impl Coverage {
    fn unprotected(&self) -> Result<Qty, NumError> {
        if self.covered >= self.inventory {
            Ok(Qty(0))
        } else {
            self.inventory.checked_sub(self.covered)
        }
    }

    /// Opens the stretch at `at` when coverage falls short, closes it when coverage catches up.
    fn update_since(&mut self, at: Ts) -> Result<(), NumError> {
        let short = self.unprotected()?.0 > 0;
        self.debt_since = match (short, self.debt_since) {
            (false, _) => None,
            (true, Some(since)) => Some(since),
            (true, None) => Some(at),
        };
        Ok(())
    }
}

/// Per-campaign inventory against acknowledged `E_rt` coverage.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct ProtectionDebtBook {
    campaigns: BTreeMap<CampaignId, Coverage>,
}

impl ProtectionDebtBook {
    pub fn new() -> ProtectionDebtBook {
        ProtectionDebtBook::default()
    }

    /// A risk-increasing fill (BUILD stage or PYRAMID layer): the filled quantity owes protection.
    pub fn record_entry_fill(
        &mut self,
        campaign_id: CampaignId,
        qty: Qty,
        at: Ts,
    ) -> Result<(), ProtectionDebtError> {
        if qty.0 <= 0 {
            return Err(ProtectionDebtError::NotPositive);
        }
        let coverage = self.campaigns.entry(campaign_id).or_default();
        coverage.inventory = coverage.inventory.checked_add(qty)?;
        coverage.update_since(at)?;
        Ok(())
    }

    /// A voluntary reduce-only fill (exit, TACTICAL, checkpoint). Never refused for debt; the
    /// resting stop keeps its quantity, and the part above the remaining inventory no longer counts.
    pub fn record_reduce_fill(
        &mut self,
        campaign_id: CampaignId,
        qty: Qty,
        at: Ts,
    ) -> Result<(), ProtectionDebtError> {
        self.apply_reduction(campaign_id, qty, false, at)
    }

    /// The `E_rt` stop itself filled: inventory and coverage both fall by `qty` (D19 "체결 = credit
    /// 소진"). Never refused for debt.
    pub fn record_protection_fill(
        &mut self,
        campaign_id: CampaignId,
        qty: Qty,
        at: Ts,
    ) -> Result<(), ProtectionDebtError> {
        self.apply_reduction(campaign_id, qty, true, at)
    }

    fn apply_reduction(
        &mut self,
        campaign_id: CampaignId,
        qty: Qty,
        consumes_coverage: bool,
        at: Ts,
    ) -> Result<(), ProtectionDebtError> {
        if qty.0 <= 0 {
            return Err(ProtectionDebtError::NotPositive);
        }
        let coverage = self.campaigns.entry(campaign_id).or_default();
        if qty > coverage.inventory {
            return Err(ProtectionDebtError::ReduceExceedsInventory {
                campaign_id,
                qty,
                inventory: coverage.inventory,
            });
        }
        coverage.inventory = coverage.inventory.checked_sub(qty)?;
        if consumes_coverage {
            coverage.covered = coverage.covered.checked_sub(qty)?.max(Qty(0));
        }
        coverage.covered = coverage.covered.min(coverage.inventory);
        if coverage.inventory.0 == 0 {
            self.campaigns.remove(&campaign_id);
            return Ok(());
        }
        coverage.update_since(at)?;
        Ok(())
    }

    /// The venue model acknowledged an `E_rt` stop of `covered_qty` (absolute, not a delta). The
    /// credit is capped at the inventory held now; later fills are not covered by it.
    pub fn record_protection_ack(
        &mut self,
        campaign_id: CampaignId,
        covered_qty: Qty,
        at: Ts,
    ) -> Result<(), ProtectionDebtError> {
        if covered_qty.0 < 0 {
            return Err(ProtectionDebtError::NotPositive);
        }
        let coverage = self.campaigns.entry(campaign_id).or_default();
        coverage.covered = covered_qty.min(coverage.inventory);
        coverage.update_since(at)?;
        Ok(())
    }

    /// The `E_rt` stop was cancelled or rejected without a fill: its credit is lost (D19).
    pub fn record_protection_lost(
        &mut self,
        campaign_id: CampaignId,
        at: Ts,
    ) -> Result<(), ProtectionDebtError> {
        if let Some(coverage) = self.campaigns.get_mut(&campaign_id) {
            coverage.covered = Qty(0);
            coverage.update_since(at)?;
        }
        Ok(())
    }

    /// Open debt of one campaign, if any.
    pub fn debt(&self, campaign_id: CampaignId) -> Result<Option<ProtectionDebt>, NumError> {
        match self.campaigns.get(&campaign_id) {
            Some(coverage) => Self::debt_of(campaign_id, coverage),
            None => Ok(None),
        }
    }

    /// Every open debt in campaign-id order (surface / why-not visibility).
    pub fn outstanding(&self) -> Result<Vec<ProtectionDebt>, NumError> {
        let mut debts = Vec::new();
        for (campaign_id, coverage) in &self.campaigns {
            if let Some(debt) = Self::debt_of(*campaign_id, coverage)? {
                debts.push(debt);
            }
        }
        Ok(debts)
    }

    /// New risk is allowed only with no open debt anywhere (module doc, decision 2).
    pub fn evaluate_risk_increase(&self) -> Result<Result<(), ProtectionDebtBlock>, NumError> {
        let debts = self.outstanding()?;
        Ok(if debts.is_empty() {
            Ok(())
        } else {
            Err(ProtectionDebtBlock { debts })
        })
    }

    fn debt_of(
        campaign_id: CampaignId,
        coverage: &Coverage,
    ) -> Result<Option<ProtectionDebt>, NumError> {
        let unprotected_qty = coverage.unprotected()?;
        Ok(match coverage.debt_since {
            Some(since) if unprotected_qty.0 > 0 => Some(ProtectionDebt {
                campaign_id,
                unprotected_qty,
                since,
            }),
            _ => None,
        })
    }
}
