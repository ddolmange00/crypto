//! Accounting identities of [`CampaignLedger`] (STRATEGY §9 ACCOUNT-01 · EXEC-05 완료 시험 "순손익
//! 항등식, 비용 이중 차감 없음"; §8 RISK-00 1 `R_filled`; T24). No IO.
//!
//! Every identity compares two independently accumulated quantities; none restates the other's
//! arithmetic. `Wallet_t = Wallet_0 + realized − fees + signed funding` and `Equity_t = Wallet_t +
//! unrealized(mark)` (ACCOUNT-01).
use crypto_domain::campaign::LayerKind;
use crypto_domain::num::{Money, Px, Qty};
use crypto_domain::symbol::Side;

use crate::reservation::CampaignBudget;
use crate::sizing::EquityInputs;

use super::{AccountingError, CampaignLedger};

/// Which identity broke.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Identity {
    /// Σ layer open qty = inventory counted from fills.
    LayerQtySum,
    /// Per layer: open ≤ filled, basis 0 ⇔ open 0, `filled_risk = u_px × filled_qty`.
    LayerShape,
    /// `Σ realized ∓ Σ open basis = Σ sold − Σ bought` (long −, short +).
    CashFlow,
    /// `realized + unrealized − fees − funding = equity delta from cash flows` at a mark.
    EquityDelta,
    /// Σ BUILD layer filled risk = `CampaignBudget::r_filled`.
    BuildRiskFilled,
    /// Σ fills of PYRAMID layer n = `CampaignBudget::pyramid_risk(n)`.
    PyramidRiskFilled,
    /// An external account's wallet delta = the ledger's (T24).
    WalletClaim,
}

/// Wallet change an external account (the shadow account) reports for this campaign.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EquityClaim {
    pub wallet_delta: Money,
}

fn broken(identity: Identity, left: i128, right: i128) -> Result<(), AccountingError> {
    if left == right {
        Ok(())
    } else {
        Err(AccountingError::IdentityBroken {
            identity,
            left,
            right,
        })
    }
}

impl CampaignLedger {
    /// The mark-free identities (run on every transition).
    pub fn validate_identities(&self) -> Result<(), AccountingError> {
        let mut layer_qty = Qty(0);
        for book in self.layers.values() {
            layer_qty = layer_qty.checked_add(book.open_qty)?;
            let shape = book.open_qty <= book.filled_qty
                && (book.open_qty.0 == 0) == (book.open_basis.0 == 0)
                && book.open_basis.0 >= 0;
            broken(Identity::LayerShape, i128::from(shape), 1)?;
            broken(
                Identity::LayerShape,
                book.filled_risk.0,
                Money::notional(book.u_px, book.filled_qty).0,
            )?;
        }
        broken(
            Identity::LayerQtySum,
            i128::from(layer_qty.0),
            i128::from(self.open_qty.0),
        )?;
        let realized = self.realized()?;
        let basis = self.open_basis()?;
        let ledger_side = match self.side {
            Side::Long => realized.checked_sub(basis)?,
            Side::Short => realized.checked_add(basis)?,
        };
        let cash = self.sold.checked_sub(self.bought)?;
        broken(Identity::CashFlow, ledger_side.0, cash.0)
    }

    /// Equity delta from cash flows alone: `Σ sold − Σ bought ± qty·mark − fees − funding`.
    pub fn compute_equity_delta(&self, mark: Px) -> Result<Money, AccountingError> {
        if mark.0 <= 0 {
            return Err(AccountingError::MarkNotPositive);
        }
        let position = Money::notional(mark, self.open_qty);
        let cash = self.sold.checked_sub(self.bought)?;
        let marked = match self.side {
            Side::Long => cash.checked_add(position)?,
            Side::Short => cash.checked_sub(position)?,
        };
        Ok(marked
            .checked_sub(self.fees_paid)?
            .checked_sub(self.funding_paid()?)?)
    }

    /// `realized + unrealized(mark) − fees − funding` against [`Self::compute_equity_delta`].
    pub fn validate_at_mark(&self, mark: Px) -> Result<Money, AccountingError> {
        self.validate_identities()?;
        let pnl = self
            .realized()?
            .checked_add(self.unrealized(mark)?)?
            .checked_sub(self.fees_paid)?
            .checked_sub(self.funding_paid()?)?;
        let delta = self.compute_equity_delta(mark)?;
        broken(Identity::EquityDelta, pnl.0, delta.0)?;
        Ok(delta)
    }

    /// Ledger wallet delta: `realized − fees − funding` (ACCOUNT-01 Wallet).
    pub fn compute_wallet_delta(&self) -> Result<Money, AccountingError> {
        Ok(self
            .realized()?
            .checked_sub(self.fees_paid)?
            .checked_sub(self.funding_paid()?)?)
    }

    /// An external wallet delta must equal the ledger's; a slippage cost subtracted a second time
    /// breaks it by exactly that amount (T24).
    pub fn assess_equity_claim(&self, claim: EquityClaim) -> Result<(), AccountingError> {
        broken(
            Identity::WalletClaim,
            claim.wallet_delta.0,
            self.compute_wallet_delta()?.0,
        )
    }

    /// Filled risk by layer kind against the reservation module's view (RISK-00 1 · reservation
    /// module doc: `R_filled` = BUILD fills, PYRAMID risk kept apart).
    pub fn validate_against_budget(&self, budget: &CampaignBudget) -> Result<(), AccountingError> {
        let mut build = Money(0);
        let mut pyramid = [Money(0); 3];
        for book in self.layers.values() {
            match book.kind {
                LayerKind::Build(_) => build = build.checked_add(book.filled_risk)?,
                LayerKind::Pyramid(layer) => {
                    let slot = pyramid
                        .get_mut(usize::from(layer))
                        .ok_or(AccountingError::UnknownLayer(book.layer_id))?;
                    *slot = slot.checked_add(book.filled_risk)?;
                }
            }
        }
        broken(Identity::BuildRiskFilled, build.0, budget.r_filled().0)?;
        for layer in 1..=2_u8 {
            broken(
                Identity::PyramidRiskFilled,
                pyramid[usize::from(layer)].0,
                budget.pyramid_risk(layer).0,
            )?;
        }
        Ok(())
    }
}

/// `account.equity_basis` inputs over open campaigns, each with its 1m mark (PARAM-00; S-13); the
/// snapshot itself is `crate::sizing::compute_equity_snapshot`.
pub fn build_equity_inputs(
    init: Money,
    campaigns: &[(&CampaignLedger, Px)],
) -> Result<EquityInputs, AccountingError> {
    let mut inputs = EquityInputs {
        init,
        realized_pnl: Money(0),
        fees_paid: Money(0),
        funding_paid: Money(0),
        unrealized_at_mark: Money(0),
    };
    for (ledger, mark) in campaigns {
        inputs.realized_pnl = inputs.realized_pnl.checked_add(ledger.realized()?)?;
        inputs.fees_paid = inputs.fees_paid.checked_add(ledger.fees_paid())?;
        inputs.funding_paid = inputs.funding_paid.checked_add(ledger.funding_paid()?)?;
        inputs.unrealized_at_mark = inputs
            .unrealized_at_mark
            .checked_add(ledger.unrealized(*mark)?)?;
    }
    Ok(inputs)
}
