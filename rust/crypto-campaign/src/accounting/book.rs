//! Layer books: increase and reduce bookings of [`super::CampaignLedger`] (decisions in the
//! parent module doc). No IO.
use crypto_domain::campaign::{Layer, LayerFields, LayerKind};
use crypto_domain::ids::LayerId;
use crypto_domain::num::{Money, NumError, Px, Qty, Ts};
use crypto_domain::shadow::ShadowFill;
use crypto_domain::symbol::Side;

use super::{AccountingError, CampaignLedger, ReduceScope};

/// One layer: cumulative entry fills and the open part.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LayerBook {
    pub layer_id: LayerId,
    pub kind: LayerKind,
    pub u_px: Px,
    /// Σ entry fill quantity (never reduced; the `Layer.qty` and `R_filled` base).
    pub filled_qty: Qty,
    /// Σ entry fill notional `px × q`.
    pub entry_notional: Money,
    /// `u_px × filled_qty` (this layer's share of `R_filled`).
    pub filled_risk: Money,
    pub open_qty: Qty,
    pub open_basis: Money,
    pub realized: Money,
    pub last_filled_at: Ts,
}

impl LayerBook {
    /// Entry average `entry_notional / filled_qty` rounded to the less favourable side.
    pub fn entry_average(&self, side: Side) -> Result<Px, NumError> {
        let unfavourable_up = side == Side::Long;
        let average = divide(
            self.entry_notional.0,
            i128::from(self.filled_qty.0),
            unfavourable_up,
        )?;
        i64::try_from(average)
            .map(Px)
            .map_err(|_| NumError::OutOfRange { target: "Px" })
    }
}

/// `num / den` (`den > 0`), ceil when `up`, floor otherwise.
pub(super) fn divide(num: i128, den: i128, up: bool) -> Result<i128, NumError> {
    if den <= 0 {
        return Err(NumError::NotPositive { what: "divisor" });
    }
    let floor = num.div_euclid(den);
    Ok(if up && num.rem_euclid(den) != 0 {
        floor + 1
    } else {
        floor
    })
}

fn mul(left: i128, right: i128, op: &'static str) -> Result<i128, NumError> {
    left.checked_mul(right).ok_or(NumError::Overflow { op })
}

impl CampaignLedger {
    pub(super) fn book_increase(
        &mut self,
        layer_id: LayerId,
        kind: LayerKind,
        u_px: Px,
        fill: &ShadowFill,
        cohort_at: Ts,
    ) -> Result<(), AccountingError> {
        if u_px.0 <= 0 {
            return Err(AccountingError::UPxNotPositive);
        }
        // The `Layer` contract (PYRAMID 1 or 2, positive qty / price / u) holds for every booked
        // fill, checked here rather than only when `layers()` exports the contracts.
        Layer::try_from(LayerFields {
            layer_id,
            kind,
            qty: fill.qty,
            avg_px: fill.px,
            u_px,
            filled_at: fill.filled_at,
        })?;
        let notional = Money::notional(fill.px, fill.qty);
        let book = self.layers.entry(layer_id).or_insert(LayerBook {
            layer_id,
            kind,
            u_px,
            filled_qty: Qty(0),
            entry_notional: Money(0),
            filled_risk: Money(0),
            open_qty: Qty(0),
            open_basis: Money(0),
            realized: Money(0),
            last_filled_at: fill.filled_at,
        });
        if book.kind != kind || book.u_px != u_px {
            return Err(AccountingError::LayerTermsChanged(layer_id));
        }
        book.filled_qty = book.filled_qty.checked_add(fill.qty)?;
        book.entry_notional = book.entry_notional.checked_add(notional)?;
        book.filled_risk = book
            .filled_risk
            .checked_add(Money::notional(u_px, fill.qty))?;
        book.open_qty = book.open_qty.checked_add(fill.qty)?;
        book.open_basis = book.open_basis.checked_add(notional)?;
        book.last_filled_at = book.last_filled_at.max(fill.filled_at);
        self.open_qty = self.open_qty.checked_add(fill.qty)?;
        self.inventory_history
            .increase(layer_id, cohort_at, fill.qty)?;
        Ok(())
    }

    /// Returns the realized price PnL of the reduce.
    pub(super) fn book_reduce(
        &mut self,
        scope: ReduceScope,
        fill: &ShadowFill,
    ) -> Result<Money, AccountingError> {
        let shares = self.allocate_reduce(scope, fill.qty)?;
        let mut realized = Money(0);
        for (layer_id, qty) in &shares {
            let side = self.side;
            let book = self
                .layers
                .get_mut(layer_id)
                .ok_or(AccountingError::UnknownLayer(*layer_id))?;
            let removed = if *qty == book.open_qty {
                book.open_basis
            } else {
                let product = mul(book.open_basis.0, i128::from(qty.0), "basis × q")?;
                Money(divide(
                    product,
                    i128::from(book.open_qty.0),
                    side == Side::Long,
                )?)
            };
            let exit = Money::notional(fill.px, *qty);
            let pnl = match side {
                Side::Long => exit.checked_sub(removed)?,
                Side::Short => removed.checked_sub(exit)?,
            };
            book.open_qty = book.open_qty.checked_sub(*qty)?;
            book.open_basis = book.open_basis.checked_sub(removed)?;
            book.realized = book.realized.checked_add(pnl)?;
            realized = realized.checked_add(pnl)?;
        }
        self.open_qty = self.open_qty.checked_sub(fill.qty)?;
        self.inventory_history
            .reduce(&shares, scope, fill.filled_at, fill.qty)?;
        Ok(realized)
    }

    /// Per-layer quantities of a reduce (module decision: pro-rata, remainder by layer id).
    fn allocate_reduce(
        &self,
        scope: ReduceScope,
        qty: Qty,
    ) -> Result<Vec<(LayerId, Qty)>, AccountingError> {
        let exceeds = |inventory: Qty| AccountingError::ReduceExceedsInventory { qty, inventory };
        if let ReduceScope::Layer(layer_id) = scope {
            let book = self
                .layers
                .get(&layer_id)
                .filter(|book| book.open_qty.0 > 0)
                .ok_or(AccountingError::UnknownLayer(layer_id))?;
            if qty > book.open_qty {
                return Err(exceeds(book.open_qty));
            }
            return Ok(vec![(layer_id, qty)]);
        }
        let quantities = self
            .layers
            .values()
            .map(|book| {
                let available = match scope {
                    ReduceScope::Through(at) => {
                        self.inventory_history.layer_at(book.layer_id, at)?
                    }
                    _ => book.open_qty,
                };
                Ok((book.layer_id, available))
            })
            .collect::<Result<Vec<_>, AccountingError>>()?;
        let total = quantities
            .iter()
            .try_fold(Qty(0), |sum, (_, q)| sum.checked_add(*q))?;
        if qty > total || total.0 == 0 {
            return Err(exceeds(total));
        }
        let mut shares: Vec<(LayerId, Qty, Qty)> = Vec::new();
        let mut assigned = 0_i128;
        for (layer_id, open_qty) in quantities.into_iter().filter(|(_, q)| q.0 > 0) {
            let product = mul(i128::from(qty.0), i128::from(open_qty.0), "q × open")?;
            let share = divide(product, i128::from(total.0), false)?;
            assigned += share;
            let share = i64::try_from(share).map_err(|_| NumError::OutOfRange { target: "Qty" })?;
            shares.push((layer_id, Qty(share), open_qty));
        }
        let mut remainder = i128::from(qty.0) - assigned;
        while remainder > 0 {
            let before = remainder;
            for (_, share, open) in shares.iter_mut() {
                if remainder > 0 && *share < *open {
                    share.0 += 1;
                    remainder -= 1;
                }
            }
            if remainder == before {
                return Err(exceeds(total));
            }
        }
        Ok(shares
            .into_iter()
            .filter(|(_, share, _)| share.0 > 0)
            .map(|(layer_id, share, _)| (layer_id, share))
            .collect())
    }
}
