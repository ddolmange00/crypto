//! Closed-campaign outcomes and open exposure on the capital axis (2026-10-19). Read from the
//! campaigns the decision state already keeps — a closed campaign stays in `campaigns` with its
//! ledger (only a never-filled one is removed) — so nothing new is held and no decision reads it.
//!
//! - `PERFORMANCE` (per package, plus `ALL`): one trade = one closed campaign that opened; its
//!   result = the campaign's wallet delta (realized − fees − funding). A win is > 0, a loss < 0; a
//!   zero result counts as a trade and neither. Rows only when the group has a trade.
//! - `EXPOSURE` (`ALL`): open inventory at the lane's last 1m close (the campaign SUMMARY mark),
//!   long, short, net = long − short, gross = long + short; all null when an open inventory has no
//!   mark.
use super::*;
use crypto_domain::num::{E8, Money};
use crypto_domain::symbol::Side;

/// Outcome tally of one group of closed campaigns (e16 sums).
#[derive(Default)]
struct Tally {
    trades: u64,
    wins: u64,
    losses: u64,
    net: i128,
    gross_profit: i128,
    gross_loss: i128,
}

fn overflow() -> ReadModelError {
    refuse("performance projection overflow")
}

/// `numerator / denominator` in e8; `None` with a zero denominator.
fn compute_ratio_e8(numerator: i128, denominator: i128) -> Result<Option<String>, ReadModelError> {
    if denominator == 0 {
        return Ok(None);
    }
    let scaled = numerator.checked_mul(i128::from(E8)).ok_or_else(overflow)?;
    Ok(Some((scaled / denominator).to_string()))
}

impl Tally {
    fn record(&mut self, net: Money) -> Result<(), ReadModelError> {
        self.trades += 1;
        self.net = self.net.checked_add(net.0).ok_or_else(overflow)?;
        if net.0 > 0 {
            self.wins += 1;
            self.gross_profit = self.gross_profit.checked_add(net.0).ok_or_else(overflow)?;
        } else if net.0 < 0 {
            self.losses += 1;
            self.gross_loss = self.gross_loss.checked_sub(net.0).ok_or_else(overflow)?;
        }
        Ok(())
    }

    fn build_row(
        &self,
        key: &str,
        package: Option<&str>,
        source: &str,
    ) -> Result<Value, ReadModelError> {
        let trades = i128::from(self.trades);
        let win_rate = compute_ratio_e8(i128::from(self.wins), trades)?;
        let profit_factor = compute_ratio_e8(self.gross_profit, self.gross_loss)?;
        let expectancy = (trades > 0).then(|| (self.net / trades).to_string());
        Ok(
            json!({"key":key,"kind":"PERFORMANCE","package_id":package,"trades":self.trades,"wins":self.wins,"losses":self.losses,"win_rate_e8":win_rate,"profit_factor_e8":profit_factor,"expectancy_e16":expectancy,"gross_profit_e16":self.gross_profit.to_string(),"gross_loss_e16":self.gross_loss.to_string(),"net_e16":self.net.to_string(),"status":"CLOSED_CAMPAIGNS","source_ref":source}),
        )
    }
}

impl Kernel<'_> {
    pub(super) fn append_performance_projection(
        &self,
        rows: &mut Rows,
        ledger_ref: &str,
    ) -> Result<(), ReadModelError> {
        let mut all = Tally::default();
        let mut packages: BTreeMap<Option<String>, Tally> = BTreeMap::new();
        for campaign in self.state.campaigns.values() {
            if campaign.is_open() || campaign.opened_at.is_none() {
                continue;
            }
            let net = campaign.ledger.compute_wallet_delta().map_err(refuse)?;
            all.record(net)?;
            let package = campaign.pin.package.as_ref().map(|pin| pin.key.id.clone());
            packages.entry(package).or_default().record(net)?;
        }
        if all.trades > 0 {
            append(
                rows,
                "capital",
                all.build_row("performance:ALL", None, ledger_ref)?,
            )?;
        }
        for (package, tally) in &packages {
            let key = format!(
                "performance:package:{}",
                package.as_deref().unwrap_or("UNPINNED")
            );
            append(
                rows,
                "capital",
                tally.build_row(&key, package.as_deref(), ledger_ref)?,
            )?;
        }
        self.append_exposure_row(rows, ledger_ref)
    }

    fn append_exposure_row(&self, rows: &mut Rows, ledger_ref: &str) -> Result<(), ReadModelError> {
        let mut long = Money(0);
        let mut short = Money(0);
        let mut unmarked = false;
        for campaign in self.state.campaigns.values() {
            if !campaign.is_open() || campaign.inventory().0 == 0 {
                continue;
            }
            let mark = self
                .lanes
                .iter()
                .find(|lane| lane.symbol() == campaign.symbol)
                .and_then(|lane| lane.feed.m1.bars.last())
                .map(|bar| bar.bar.close);
            let Some(mark) = mark else {
                unmarked = true;
                continue;
            };
            let notional = Money::notional(mark, campaign.inventory());
            match campaign.side {
                Side::Long => long = long.checked_add(notional).map_err(refuse)?,
                Side::Short => short = short.checked_add(notional).map_err(refuse)?,
            }
        }
        let net = long.checked_sub(short).map_err(refuse)?;
        let gross = long.checked_add(short).map_err(refuse)?;
        let value = |money: Money| (!unmarked).then(|| money.0.to_string());
        append(
            rows,
            "capital",
            json!({"key":"exposure:ALL","kind":"EXPOSURE","long_exposure_e16":value(long),"short_exposure_e16":value(short),"net_exposure_e16":value(net),"gross_exposure_e16":value(gross),"status":if unmarked {"MARK_MISSING"} else {"OPEN_INVENTORY_AT_LAST_1M_CLOSE"},"source_ref":ledger_ref}),
        )
    }
}
