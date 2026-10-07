//! Funding full amounts and append-only corrections (I43 C). No IO.
use super::*;
use crypto_domain::funding::FundingSource;
use crypto_domain::ids::Digest32;

/// Full amounts are rounded once; a correction posts only their exact difference.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FundingCorrection {
    pub source_id: Digest32,
    pub at: Ts,
    pub original_amount: Money,
    pub previous_inventory: Qty,
    pub inventory: Qty,
    pub previous_amount: Money,
    pub corrected_amount: Money,
    pub delta: Money,
    pub paid_cost_delta: Money,
}

impl CampaignLedger {
    pub fn funding_corrections(&self) -> &[FundingCorrection] {
        &self.funding_corrections
    }

    /// Caller supplies a covered original source interval. No original posting within that
    /// interval means zero exposure; an unavailable original source must never be guessed.
    pub fn correct_funding_source(
        &mut self,
        source: &FundingSource,
    ) -> Result<Option<FundingCorrection>, AccountingError> {
        if self.funding.iter().any(|entry| {
            entry.at == source.settlement_at
                && (entry.source_id != Some(source.source_id)
                    || entry.rate != source.rate
                    || entry.basis != source.basis
                    || source.mark.is_none_or(|mark| mark.px != entry.mark))
        }) {
            return Err(AccountingError::FundingSourceMismatch);
        }
        let original = self
            .funding
            .iter()
            .find(|e| e.source_id == Some(source.source_id));
        let previous = self.funding_current.get(&source.source_id).or(original);
        let inventory = self.inventory_before(source.settlement_at)?;
        if previous.map_or(Qty(0), |e| e.inventory) == inventory {
            return Ok(None);
        }
        let mark = source
            .mark
            .ok_or(AccountingError::FundingMarkUnavailable)?
            .px;
        let next = calculate_funding(
            self.side,
            source.settlement_at,
            mark,
            inventory,
            source.rate,
            source.basis,
            Some(source.source_id),
        )?;
        let previous_amount = previous.map_or(Money(0), |e| e.amount);
        let correction = FundingCorrection {
            source_id: source.source_id,
            at: source.settlement_at,
            original_amount: original.map_or(Money(0), |e| e.amount),
            previous_inventory: previous.map_or(Qty(0), |e| e.inventory),
            inventory,
            previous_amount,
            corrected_amount: next.amount,
            delta: next.amount.checked_sub(previous_amount)?,
            paid_cost_delta: Money(next.amount.0.max(0))
                .checked_sub(Money(previous_amount.0.max(0)))?,
        };
        self.funding_current.insert(source.source_id, next);
        self.funding_corrections.push(correction);
        Ok(Some(correction))
    }

    /// Settles funding on the inventory; `None` when there is no inventory.
    pub fn record_funding(
        &mut self,
        settlement: FundingSettlement,
        fallback: Rate,
    ) -> Result<Option<FundingEntry>, AccountingError> {
        if settlement.mark.0 <= 0 {
            return Err(AccountingError::MarkNotPositive);
        }
        if fallback.0 <= 0 {
            return Err(AccountingError::FundingFallbackNotPositive(fallback));
        }
        let (rate, basis) = match settlement.rate {
            Some(rate) => (rate, FundingBasis::Observed),
            None => (fallback, FundingBasis::FallbackAssumed),
        };
        self.book_funding(settlement.at, settlement.mark, rate, basis, None)
    }

    /// Books the validated immutable runtime selection through the same cash-flow calculation.
    pub fn record_funding_source(
        &mut self,
        source: &crypto_domain::funding::FundingSource,
    ) -> Result<Option<FundingEntry>, AccountingError> {
        let mark = source
            .mark
            .ok_or(AccountingError::FundingMarkUnavailable)?
            .px;
        self.book_funding(
            source.settlement_at,
            mark,
            source.rate,
            source.basis,
            Some(source.source_id),
        )
    }

    fn book_funding(
        &mut self,
        at: Ts,
        mark: Px,
        rate: Rate,
        basis: FundingBasis,
        source_id: Option<crypto_domain::ids::Digest32>,
    ) -> Result<Option<FundingEntry>, AccountingError> {
        let inventory = self.inventory_before(at)?;
        if inventory.0 == 0 {
            return Ok(None);
        }
        let entry = calculate_funding(self.side, at, mark, inventory, rate, basis, source_id)?;
        self.funding.push(entry);
        Ok(Some(entry))
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn calculate_funding(
    side: Side,
    at: Ts,
    mark: Px,
    inventory: Qty,
    rate: Rate,
    basis: FundingBasis,
    source_id: Option<Digest32>,
) -> Result<FundingEntry, AccountingError> {
    let notional = Money::notional(mark, inventory);
    let pays = match basis {
        FundingBasis::FallbackAssumed => true,
        FundingBasis::Observed => (rate.0 >= 0) == (side == Side::Long),
    };
    let magnitude = Rate(rate.0.checked_abs().ok_or(NumError::Overflow {
        op: "|funding rate|",
    })?);
    let amount = if pays {
        settle_cash_flow(notional, magnitude, CashFlow::Pay)?
    } else {
        Money(-settle_cash_flow(notional, magnitude, CashFlow::Receive)?.0)
    };
    Ok(FundingEntry {
        at,
        mark,
        inventory,
        source_id,
        notional,
        rate,
        amount,
        basis,
    })
}
