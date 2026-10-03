//! Campaign ledger from shadow fills: partial fills, entry average, fees, funding, realized and
//! unrealized PnL, and the accounting identities (PLAN I30 C70-07 · C70-08; STRATEGY §9 EXEC-00 ·
//! EXEC-04 "늦은 체결은 삭제하지 않고 실제 재고로 기장" · ACCOUNT-01 · §12 PARAM-00 `fees` ·
//! `cost.funding_fallback` · `account.equity_basis`; §6 MGMT-03 순서 6 "체결분만 재고로 기장";
//! ARCHITECTURE §5-1 Money e16 · §5-2 "수수료·펀딩: 지불 ceil, 수취 floor"; T15 T21 T24). No IO.
//!
//! One [`CampaignLedger`] per campaign books every [`ShadowFill`] as it happens (a partial fill is
//! a first-class event, never waited for). Increase fills open or extend a layer (BUILD stage or
//! PYRAMID layer); reduce-only fills realize PnL against the removed cost basis. All amounts are
//! exact Money e16 (`px_e8 × qty_e8`); there are no floats.
//!
//! Identities checked on every transition ([`CampaignLedger::validate_identities`], module
//! [`identity`]): Σ layer open qty = campaign inventory; per layer `filled_risk = u_px ×
//! filled_qty`, `open ≤ filled`, no basis without inventory; the cash identity
//! `Σ realized ∓ Σ open basis = Σ sold − Σ bought` (long −, short +), which with a mark is
//! `realized + unrealized − fees − funding = equity delta` computed from cash flows alone
//! ([`CampaignLedger::validate_at_mark`]). Cross-module: BUILD / PYRAMID filled risk against
//! `reservation::CampaignBudget` ([`CampaignLedger::validate_against_budget`]); an external
//! account's wallet against the ledger ([`CampaignLedger::assess_equity_claim`], T24).
//!
//! Decisions (canon silent):
//! - **Cost basis, not an average price, carries PnL.** Each layer keeps its open basis as exact
//!   Money. A reduce removes `basis × q / open` rounded against the account (long ceil, short
//!   floor, so realized PnL is never overstated); the whole basis on the last unit. Because
//!   unrealized is `qty × mark − basis` (long), realized + unrealized equals the cash flows exactly
//!   whatever the rounding. `Layer.avg_px` (entry average) is derived for the contract: long ceil,
//!   short floor (the less favourable side).
//! - **Campaign-wide reduces are pro-rata by open quantity** (MGMT-04 "현재 재고에 적용"): each
//!   layer takes `floor(q × open_i / open)`, the remaining 1e-8 units go one each to layers in
//!   ascending `layer_id` that still hold inventory. A layer-only reduce (`PYRAMID_RETEST_FAIL`
//!   "레이어만 EXIT") names its layer.
//! - **A layer has one `u_px`** (the `Layer` contract field): every partial fill of a layer carries
//!   the granted `u(P)`; a different value or kind is refused, so `filled_risk = u_px × Σ q`.
//! - **Fees are recomputed and compared.** The fill's fee must equal `notional × rate(liquidity)`
//!   paid and ceiled (`settle_cash_flow` Pay); a mismatch is refused (a double-counted cumulative
//!   fee, the Arm A `test_cumulative_fee_on_filled_event_double_counts_the_partial_delta` case). A
//!   received fee (rebate) cannot occur: `ShadowFill.fee ≥ 0` and PARAM-00 `fees` are paid rates.
//! - **Funding** is settled on the inventory notional at the settlement mark: rate > 0 long pays
//!   (ceil) / short receives (floor), rate < 0 the reverse. A missing rate is the PARAM-00
//!   `cost.funding_fallback` 0.01 % per interval paid by either side (EVID-00 "펀딩은 0.01%/8h
//!   지불 가정"), tagged [`FundingBasis::FallbackAssumed`] (card tag `FUNDING_ESTIMATED`).
//! - **Slippage is inside the fill price** (ACCOUNT-01 "이미 그 가격에 반영된 spread/slippage를
//!   현금 비용으로 다시 빼지 않는다"): the cost against the decision mid is a diagnostic
//!   ([`CampaignLedger::execution_cost_vs_mid`]) outside every identity (T24).
//! - `Layer.filled_at` is the time of the layer's latest entry fill.
mod book;
pub mod identity;
mod inventory;

use std::collections::BTreeMap;

use crypto_domain::campaign::{Layer, LayerFields, LayerKind};
use crypto_domain::error::ContractError;
use crypto_domain::ids::{CampaignId, LayerId};
use crypto_domain::num::{CashFlow, Money, NumError, Px, Qty, Rate, Ts, settle_cash_flow};
use crypto_domain::shadow::ShadowFill;
use crypto_domain::symbol::Side;
use crypto_scenario::risk_geometry::FeeSchedule;

use crate::protection_debt::{ProtectionDebtBook, ProtectionDebtError};

pub use book::LayerBook;
pub use crypto_domain::funding::FundingBasis;
pub use identity::{EquityClaim, Identity, build_equity_inputs};

/// Maker (post-only resting) or taker fill (PARAM-00 `fees`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Liquidity {
    Maker,
    Taker,
}

/// Why inventory is being reduced (protection debt treats the two differently, D19).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReduceCause {
    /// Reduce-only exit, REDUCE, TACTICAL, checkpoint.
    Voluntary,
    /// The `E_rt` stop itself filled (MGMT-01 R2).
    ProtectionStop,
}

/// Which inventory a reduce-only fill takes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReduceScope {
    /// Pro-rata over every layer (module decision).
    Campaign,
    /// One layer only (`PYRAMID_RETEST_FAIL`).
    Layer(LayerId),
    /// Surviving inventory that entered no later than this protected minute's close.
    Through(Ts),
}

/// What a fill does to the campaign.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FillTarget {
    /// Risk-increasing fill of a BUILD stage or PYRAMID layer at the granted `u(P)` per unit.
    Increase {
        layer_id: LayerId,
        kind: LayerKind,
        u_px: Px,
    },
    Reduce {
        scope: ReduceScope,
        cause: ReduceCause,
    },
}

/// One shadow fill with the campaign context the fill record does not carry.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LedgerFill<'a> {
    pub fill: &'a ShadowFill,
    pub target: FillTarget,
    pub liquidity: Liquidity,
    /// Decision mid of the intent, for the execution-cost diagnostic only (ACCOUNT-01).
    pub decision_mid: Option<Px>,
}

/// What the protection-debt book must record for a fill (single source: the ledger decides).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DebtPosting {
    Entry(Qty),
    Reduce(Qty),
    ProtectionFill(Qty),
}

/// Result of booking one fill.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FillPosting {
    pub fee: Money,
    /// Realized price PnL of this fill (0 for an increase).
    pub realized: Money,
    pub debt: DebtPosting,
}

/// A funding settlement of the open inventory.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FundingSettlement {
    pub at: Ts,
    pub mark: Px,
    /// Signed venue rate for the interval; `None` = missing.
    pub rate: Option<Rate>,
}

/// One booked funding amount; `amount` > 0 paid, < 0 received.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FundingEntry {
    pub at: Ts,
    pub mark: Px,
    pub inventory: Qty,
    /// None only for legacy pure accounting callers without a runtime selection.
    pub source_id: Option<crypto_domain::ids::Digest32>,
    pub notional: Money,
    pub rate: Rate,
    pub amount: Money,
    pub basis: FundingBasis,
}

/// Misuse, refusal or a broken identity.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum AccountingError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    ProtectionDebt(#[from] ProtectionDebtError),
    #[error("mark price must be positive")]
    MarkNotPositive,
    #[error("immutable funding source has no historical mark")]
    FundingMarkUnavailable,
    #[error("u(P) must be positive")]
    UPxNotPositive,
    /// `cost.funding_fallback` is a positive paid rate (PARAM-00 "0.01%/8h 지불 가정").
    #[error("funding fallback {0:?} must be a positive paid rate")]
    FundingFallbackNotPositive(Rate),
    #[error("fill fee {recorded:?} differs from notional × rate = {computed:?}")]
    FeeMismatch { recorded: Money, computed: Money },
    #[error("layer {0:?} holds no inventory")]
    UnknownLayer(LayerId),
    #[error("layer {0:?} filled again with another kind or u(P)")]
    LayerTermsChanged(LayerId),
    #[error("reduce {qty:?} exceeds inventory {inventory:?}")]
    ReduceExceedsInventory { qty: Qty, inventory: Qty },
    #[error("inventory history is no longer retained at {0:?}")]
    InventoryHistoryExpired(Ts),
    #[error("inventory history becomes negative at {0:?}")]
    NegativeHistoricalInventory(Ts),
    #[error(
        "inventory history differs from actual {qty:?}: economic={economic:?}, surviving={surviving:?}"
    )]
    InventoryHistoryMismatch {
        qty: Qty,
        economic: Qty,
        surviving: Qty,
    },
    #[error("accounting identity {identity:?} broken: {left} ≠ {right}")]
    IdentityBroken {
        identity: Identity,
        left: i128,
        right: i128,
    },
}

/// Ledger of one campaign (module doc).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CampaignLedger {
    campaign_id: CampaignId,
    side: Side,
    fees: FeeSchedule,
    layers: BTreeMap<LayerId, LayerBook>,
    /// Inventory counted from fills alone (independent of the layer books).
    open_qty: Qty,
    bought: Money,
    sold: Money,
    fees_paid: Money,
    funding: Vec<FundingEntry>,
    execution_cost_vs_mid: Money,
    inventory_history: inventory::InventoryHistory,
}

impl CampaignLedger {
    pub fn open(campaign_id: CampaignId, side: Side, fees: FeeSchedule) -> CampaignLedger {
        CampaignLedger {
            campaign_id,
            side,
            fees,
            layers: BTreeMap::new(),
            open_qty: Qty(0),
            bought: Money(0),
            sold: Money(0),
            fees_paid: Money(0),
            funding: Vec::new(),
            execution_cost_vs_mid: Money(0),
            inventory_history: inventory::InventoryHistory::default(),
        }
    }

    pub fn campaign_id(&self) -> CampaignId {
        self.campaign_id
    }

    pub fn side(&self) -> Side {
        self.side
    }

    /// Inventory (sum of fills).
    pub fn open_qty(&self) -> Qty {
        self.open_qty
    }

    /// Actual surviving cohorts for the shadow evaluator; future entries are excluded by lookup.
    pub fn protection_quantities(&self) -> &BTreeMap<Ts, Qty> {
        self.inventory_history.surviving()
    }

    /// Holdings immediately before the settlement instant (funding precedes same-close fills).
    pub fn inventory_before(&self, at: Ts) -> Result<Qty, AccountingError> {
        self.inventory_history.before(at)
    }

    /// Compact a settled memory prefix; callers retain all pending protection/funding instants.
    pub fn retain_inventory_from(&mut self, at: Ts) -> Result<(), AccountingError> {
        self.inventory_history.retain_from(at)?;
        self.inventory_history.validate_current(self.open_qty)
    }

    pub fn layer(&self, layer_id: LayerId) -> Option<&LayerBook> {
        self.layers.get(&layer_id)
    }

    pub fn layer_books(&self) -> impl Iterator<Item = &LayerBook> {
        self.layers.values()
    }

    pub fn fees_paid(&self) -> Money {
        self.fees_paid
    }

    pub fn funding_entries(&self) -> &[FundingEntry] {
        &self.funding
    }

    /// Σ funding, positive = paid.
    pub fn funding_paid(&self) -> Result<Money, NumError> {
        self.funding
            .iter()
            .try_fold(Money(0), |sum, entry| sum.checked_add(entry.amount))
    }

    /// Σ realized price PnL (before fees and funding).
    pub fn realized(&self) -> Result<Money, NumError> {
        self.layers
            .values()
            .try_fold(Money(0), |sum, layer| sum.checked_add(layer.realized))
    }

    /// Σ open cost basis.
    pub fn open_basis(&self) -> Result<Money, NumError> {
        self.layers
            .values()
            .try_fold(Money(0), |sum, layer| sum.checked_add(layer.open_basis))
    }

    /// Average price of the inventory `open basis / open qty` (`manage` `PositionFacts.avg_px`),
    /// rounded to the less favourable side like the layer entry average; `None` when flat.
    pub fn open_average(&self) -> Result<Option<Px>, NumError> {
        if self.open_qty.0 == 0 {
            return Ok(None);
        }
        let average = book::divide(
            self.open_basis()?.0,
            i128::from(self.open_qty.0),
            self.side == Side::Long,
        )?;
        i64::try_from(average)
            .map(|value| Some(Px(value)))
            .map_err(|_| NumError::OutOfRange { target: "Px" })
    }

    /// Unrealized price PnL of the inventory at `mark` (long `q·mark − basis`, short the reverse).
    pub fn unrealized(&self, mark: Px) -> Result<Money, AccountingError> {
        if mark.0 <= 0 {
            return Err(AccountingError::MarkNotPositive);
        }
        let value = Money::notional(mark, self.open_qty);
        let basis = self.open_basis()?;
        Ok(match self.side {
            Side::Long => value.checked_sub(basis)?,
            Side::Short => basis.checked_sub(value)?,
        })
    }

    /// Cost of the fills against their decision mids (diagnostic, outside every identity).
    pub fn execution_cost_vs_mid(&self) -> Money {
        self.execution_cost_vs_mid
    }

    /// Filled layers as `Layer` contracts (qty = filled quantity, T15; entry average, module doc).
    pub fn layers(&self) -> Result<Vec<Layer>, AccountingError> {
        self.layers
            .values()
            .map(|book| {
                Ok(Layer::try_from(LayerFields {
                    layer_id: book.layer_id,
                    kind: book.kind,
                    qty: book.filled_qty,
                    avg_px: book.entry_average(self.side)?,
                    u_px: book.u_px,
                    filled_at: book.last_filled_at,
                })?)
            })
            .collect()
    }

    /// Books one fill and re-checks the identities (module doc).
    pub fn record_fill(&mut self, fill: LedgerFill<'_>) -> Result<FillPosting, AccountingError> {
        let shadow = fill.fill;
        let notional = Money::notional(shadow.px, shadow.qty);
        let rate = match fill.liquidity {
            Liquidity::Maker => self.fees.maker,
            Liquidity::Taker => self.fees.taker,
        };
        let computed = settle_cash_flow(notional, rate, CashFlow::Pay)?;
        if computed != shadow.fee {
            return Err(AccountingError::FeeMismatch {
                recorded: shadow.fee,
                computed,
            });
        }
        let mut next = self.clone();
        let (realized, debt, buys) = match fill.target {
            FillTarget::Increase {
                layer_id,
                kind,
                u_px,
            } => {
                next.book_increase(layer_id, kind, u_px, shadow)?;
                (
                    Money(0),
                    DebtPosting::Entry(shadow.qty),
                    self.side == Side::Long,
                )
            }
            FillTarget::Reduce { scope, cause } => {
                let realized = next.book_reduce(scope, shadow)?;
                let debt = match cause {
                    ReduceCause::Voluntary => DebtPosting::Reduce(shadow.qty),
                    ReduceCause::ProtectionStop => DebtPosting::ProtectionFill(shadow.qty),
                };
                (realized, debt, self.side == Side::Short)
            }
        };
        if buys {
            next.bought = next.bought.checked_add(notional)?;
        } else {
            next.sold = next.sold.checked_add(notional)?;
        }
        next.fees_paid = next.fees_paid.checked_add(shadow.fee)?;
        if let Some(mid) = fill.decision_mid {
            let adverse = if buys {
                shadow.px.checked_sub(mid)?
            } else {
                mid.checked_sub(shadow.px)?
            };
            next.execution_cost_vs_mid = next
                .execution_cost_vs_mid
                .checked_add(Money::notional(adverse, shadow.qty))?;
        }
        next.validate_identities()?;
        next.inventory_history.validate_current(next.open_qty)?;
        *self = next;
        Ok(FillPosting {
            fee: shadow.fee,
            realized,
            debt,
        })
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
        let notional = Money::notional(mark, inventory);
        let pays = match basis {
            FundingBasis::FallbackAssumed => true,
            FundingBasis::Observed => (rate.0 >= 0) == (self.side == Side::Long),
        };
        let magnitude = Rate(rate.0.checked_abs().ok_or(NumError::Overflow {
            op: "|funding rate|",
        })?);
        let amount = if pays {
            settle_cash_flow(notional, magnitude, CashFlow::Pay)?
        } else {
            Money(-settle_cash_flow(notional, magnitude, CashFlow::Receive)?.0)
        };
        let entry = FundingEntry {
            at,
            mark,
            inventory,
            source_id,
            notional,
            rate,
            amount,
            basis,
        };
        self.funding.push(entry);
        Ok(Some(entry))
    }

    /// Applies a fill's posting to the protection-debt book.
    pub fn apply_debt_posting(
        &self,
        posting: DebtPosting,
        book: &mut ProtectionDebtBook,
        at: Ts,
    ) -> Result<(), AccountingError> {
        match posting {
            DebtPosting::Entry(qty) => book.record_entry_fill(self.campaign_id, qty, at)?,
            DebtPosting::Reduce(qty) => book.record_reduce_fill(self.campaign_id, qty, at)?,
            DebtPosting::ProtectionFill(qty) => {
                book.record_protection_fill(self.campaign_id, qty, at)?
            }
        }
        Ok(())
    }
}
