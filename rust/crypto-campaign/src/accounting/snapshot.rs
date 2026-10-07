//! Full accounting owner state; decoding never substitutes a summary or a new fill.
use super::*;
use crate::snapshot::{
    SnapshotBudget, SnapshotError, SnapshotLimits, financial, ordered_map, require,
};
use crypto_domain::ids::Digest32;
use serde::{Deserialize, Serialize};

pub const LEDGER_SNAPSHOT_SCHEMA: &str = "crypto.v3.CampaignLedgerSnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LayerBookSnapshot {
    pub layer_id: LayerId,
    pub kind: LayerKind,
    pub u_px: Px,
    pub filled_qty: Qty,
    pub entry_notional: Money,
    pub filled_risk: Money,
    pub open_qty: Qty,
    pub open_basis: Money,
    pub realized: Money,
    pub last_filled_at: Ts,
}

impl From<&LayerBook> for LayerBookSnapshot {
    fn from(book: &LayerBook) -> Self {
        Self {
            layer_id: book.layer_id,
            kind: book.kind,
            u_px: book.u_px,
            filled_qty: book.filled_qty,
            entry_notional: book.entry_notional,
            filled_risk: book.filled_risk,
            open_qty: book.open_qty,
            open_basis: book.open_basis,
            realized: book.realized,
            last_filled_at: book.last_filled_at,
        }
    }
}

impl LayerBookSnapshot {
    fn restore(self) -> Result<LayerBook, SnapshotError> {
        require(
            self.filled_qty.0 > 0 && self.open_qty.0 >= 0 && self.open_qty <= self.filled_qty,
            "invalid filled/open layer quantity",
        )?;
        require(
            self.entry_notional.0 > 0
                && self.open_basis.0 >= 0
                && self.open_basis <= self.entry_notional,
            "invalid layer entry/open basis",
        )?;
        let book = LayerBook {
            layer_id: self.layer_id,
            kind: self.kind,
            u_px: self.u_px,
            filled_qty: self.filled_qty,
            entry_notional: self.entry_notional,
            filled_risk: self.filled_risk,
            open_qty: self.open_qty,
            open_basis: self.open_basis,
            realized: self.realized,
            last_filled_at: self.last_filled_at,
        };
        require(book.u_px.0 > 0, "nonpositive layer risk price")?;
        Ok(book)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingEntrySnapshot {
    pub at: Ts,
    pub mark: Px,
    pub inventory: Qty,
    pub source_id: Option<Digest32>,
    pub notional: Money,
    pub rate: Rate,
    pub amount: Money,
    pub basis: FundingBasis,
}

impl From<FundingEntry> for FundingEntrySnapshot {
    fn from(entry: FundingEntry) -> Self {
        Self {
            at: entry.at,
            mark: entry.mark,
            inventory: entry.inventory,
            source_id: entry.source_id,
            notional: entry.notional,
            rate: entry.rate,
            amount: entry.amount,
            basis: entry.basis,
        }
    }
}

impl FundingEntrySnapshot {
    fn restore(self, side: Side) -> Result<FundingEntry, SnapshotError> {
        require(
            self.mark.0 > 0 && self.inventory.0 >= 0,
            "invalid funding mark/inventory",
        )?;
        require(
            self.basis != FundingBasis::FallbackAssumed || self.rate.0 > 0,
            "fallback funding must retain a positive paid rate",
        )?;
        let entry = funding::calculate_funding(
            side,
            self.at,
            self.mark,
            self.inventory,
            self.rate,
            self.basis,
            self.source_id,
        )
        .map_err(financial)?;
        require(
            entry.notional == self.notional && entry.amount == self.amount,
            "funding amount differs from full rounded amount",
        )?;
        Ok(entry)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingCorrectionSnapshot {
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

impl From<FundingCorrection> for FundingCorrectionSnapshot {
    fn from(value: FundingCorrection) -> Self {
        Self {
            source_id: value.source_id,
            at: value.at,
            original_amount: value.original_amount,
            previous_inventory: value.previous_inventory,
            inventory: value.inventory,
            previous_amount: value.previous_amount,
            corrected_amount: value.corrected_amount,
            delta: value.delta,
            paid_cost_delta: value.paid_cost_delta,
        }
    }
}

impl From<FundingCorrectionSnapshot> for FundingCorrection {
    fn from(value: FundingCorrectionSnapshot) -> Self {
        Self {
            source_id: value.source_id,
            at: value.at,
            original_amount: value.original_amount,
            previous_inventory: value.previous_inventory,
            inventory: value.inventory,
            previous_amount: value.previous_amount,
            corrected_amount: value.corrected_amount,
            delta: value.delta,
            paid_cost_delta: value.paid_cost_delta,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CampaignLedgerSnapshot {
    pub schema: String,
    pub campaign_id: CampaignId,
    pub side: Side,
    pub maker_fee: Rate,
    pub taker_fee: Rate,
    pub layers: Vec<LayerBookSnapshot>,
    pub open_qty: Qty,
    pub bought: Money,
    pub sold: Money,
    pub fees_paid: Money,
    pub funding: Vec<FundingEntrySnapshot>,
    pub funding_corrections: Vec<FundingCorrectionSnapshot>,
    pub funding_current: Vec<(Digest32, FundingEntrySnapshot)>,
    pub execution_cost_vs_mid: Money,
    pub inventory_history: InventoryHistorySnapshot,
}

impl CampaignLedger {
    /// The runtime binds these bytes to the original owner, config and confirmed writer boundary.
    pub fn capture_snapshot(&self) -> CampaignLedgerSnapshot {
        CampaignLedgerSnapshot {
            schema: LEDGER_SNAPSHOT_SCHEMA.into(),
            campaign_id: self.campaign_id,
            side: self.side,
            maker_fee: self.fees.maker,
            taker_fee: self.fees.taker,
            layers: self.layers.values().map(LayerBookSnapshot::from).collect(),
            open_qty: self.open_qty,
            bought: self.bought,
            sold: self.sold,
            fees_paid: self.fees_paid,
            funding: self.funding.iter().copied().map(Into::into).collect(),
            funding_corrections: self
                .funding_corrections
                .iter()
                .copied()
                .map(Into::into)
                .collect(),
            funding_current: self
                .funding_current
                .iter()
                .map(|(id, entry)| (*id, (*entry).into()))
                .collect(),
            execution_cost_vs_mid: self.execution_cost_vs_mid,
            inventory_history: self.inventory_history.capture_snapshot(),
        }
    }

    pub fn restore_snapshot_checked(
        snapshot: CampaignLedgerSnapshot,
        limits: SnapshotLimits,
    ) -> Result<Self, SnapshotError> {
        require(
            snapshot.schema == LEDGER_SNAPSHOT_SCHEMA,
            "unknown campaign ledger schema",
        )?;
        let mut budget = SnapshotBudget::new(limits)?;
        for entries in [
            snapshot.layers.len(),
            snapshot.funding.len(),
            snapshot.funding_corrections.len(),
            snapshot.funding_current.len(),
        ] {
            budget.charge(entries)?;
        }
        require(
            snapshot.maker_fee.0 >= 0 && snapshot.taker_fee.0 >= 0,
            "negative fee schedule",
        )?;
        require(
            snapshot.open_qty.0 >= 0
                && snapshot.bought.0 >= 0
                && snapshot.sold.0 >= 0
                && snapshot.fees_paid.0 >= 0,
            "negative accounting total",
        )?;
        let layers = ordered_map(
            snapshot
                .layers
                .into_iter()
                .map(|layer| Ok((layer.layer_id, layer.restore()?)))
                .collect::<Result<Vec<_>, SnapshotError>>()?,
        )?;
        let funding = snapshot
            .funding
            .into_iter()
            .map(|entry| entry.restore(snapshot.side))
            .collect::<Result<Vec<_>, _>>()?;
        require(
            funding.iter().all(|entry| entry.inventory.0 > 0),
            "original funding has no exposure",
        )?;
        let current = ordered_map(snapshot.funding_current)?;
        let funding_current = current
            .into_iter()
            .map(|(id, entry)| {
                require(
                    entry.source_id == Some(id),
                    "funding current owner differs from source id",
                )?;
                Ok((id, entry.restore(snapshot.side)?))
            })
            .collect::<Result<BTreeMap<_, _>, SnapshotError>>()?;
        let inventory_history = inventory::InventoryHistory::restore_snapshot_checked(
            snapshot.inventory_history,
            &mut budget,
        )?;
        let ledger = Self {
            campaign_id: snapshot.campaign_id,
            side: snapshot.side,
            fees: FeeSchedule {
                maker: snapshot.maker_fee,
                taker: snapshot.taker_fee,
            },
            layers,
            open_qty: snapshot.open_qty,
            bought: snapshot.bought,
            sold: snapshot.sold,
            fees_paid: snapshot.fees_paid,
            funding,
            funding_corrections: snapshot
                .funding_corrections
                .into_iter()
                .map(Into::into)
                .collect(),
            funding_current,
            execution_cost_vs_mid: snapshot.execution_cost_vs_mid,
            inventory_history,
        };
        ledger.validate_snapshot()?;
        Ok(ledger)
    }

    fn validate_snapshot(&self) -> Result<(), SnapshotError> {
        self.validate_identities().map_err(financial)?;
        self.layers().map_err(financial)?; // Checked Layer contracts and exact entry averages.
        self.inventory_history
            .validate_current(self.open_qty)
            .map_err(financial)?;
        self.inventory_history.validate_layers(&self.layers)?;
        let entries = self
            .layers
            .values()
            .try_fold(Money(0), |sum, layer| sum.checked_add(layer.entry_notional))
            .map_err(financial)?;
        let increases = match self.side {
            Side::Long => self.bought,
            Side::Short => self.sold,
        };
        require(
            entries == increases,
            "entry notionals differ from cumulative increase cash",
        )?;
        self.validate_funding_snapshot()?;
        self.funding_paid().map_err(financial)?;
        Ok(())
    }

    fn validate_funding_snapshot(&self) -> Result<(), SnapshotError> {
        let mut originals = BTreeMap::new();
        for entry in &self.funding {
            if let Some(id) = entry.source_id {
                require(
                    originals.insert(id, *entry).is_none(),
                    "duplicate original funding source",
                )?;
            }
        }
        let mut preceding = originals.clone();
        let mut corrected = std::collections::BTreeSet::new();
        for correction in &self.funding_corrections {
            let id = correction.source_id;
            let original = originals.get(&id);
            let previous = preceding.get(&id);
            let metadata = original.or_else(|| self.funding_current.get(&id)).ok_or(
                SnapshotError::Invalid("funding correction has no source metadata"),
            )?;
            require(
                correction.at == metadata.at
                    && correction.inventory.0 >= 0
                    && correction.original_amount
                        == original.map_or(Money(0), |entry| entry.amount)
                    && correction.previous_inventory
                        == previous.map_or(Qty(0), |entry| entry.inventory)
                    && correction.previous_amount
                        == previous.map_or(Money(0), |entry| entry.amount),
                "funding correction predecessor differs",
            )?;
            require(
                correction.inventory != correction.previous_inventory,
                "funding correction did not change exposure",
            )?;
            let next = funding::calculate_funding(
                self.side,
                metadata.at,
                metadata.mark,
                correction.inventory,
                metadata.rate,
                metadata.basis,
                Some(id),
            )
            .map_err(financial)?;
            require(
                next.amount == correction.corrected_amount
                    && next
                        .amount
                        .checked_sub(correction.previous_amount)
                        .map_err(financial)?
                        == correction.delta
                    && Money(next.amount.0.max(0))
                        .checked_sub(Money(correction.previous_amount.0.max(0)))
                        .map_err(financial)?
                        == correction.paid_cost_delta,
                "funding correction full amount/delta differs",
            )?;
            preceding.insert(id, next);
            corrected.insert(id);
        }
        require(
            corrected.len() == self.funding_current.len(),
            "funding current includes an uncorrected source",
        )?;
        for (id, current) in &self.funding_current {
            require(
                corrected.contains(id) && preceding.get(id) == Some(current),
                "funding correction final cursor differs",
            )?;
        }
        Ok(())
    }
}
