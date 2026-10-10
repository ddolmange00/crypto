//! Read-only shared account at the actual completed native cut. No decision or fill simulation.
use std::collections::BTreeMap;

use crypto_domain::symbol::Symbol;
use serde::{Deserialize, Serialize};

use super::{Kernel, KernelError};
use crate::replay::kernel_stage::account::read_account_by_symbol;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EconomicMark {
    pub symbol: Symbol,
    pub price_e8: Option<String>,
    pub available_at_us: Option<i64>,
    pub open_qty_e8: String,
}

/// Fixed-point balances and source marks, with no profitability verdict from one sample.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EconomicReport {
    pub schema: String,
    pub as_of_us: Option<i64>,
    pub equity_init_e16: String,
    pub wallet_e16: String,
    pub realized_e16: String,
    pub fees_e16: String,
    pub funding_e16: String,
    pub unrealized_e16: Option<String>,
    pub equity_e16: Option<String>,
    pub net_e16: Option<String>,
    pub funding_settlements: u64,
    pub funding_fallback_settlements: u64,
    pub open_campaigns: u64,
    pub campaigns_seen: u64,
    pub marks: Vec<EconomicMark>,
    pub mark_basis: String,
    pub chain_seq: u64,
    pub chain_head: String,
    pub queued_rows: usize,
    pub pending_boundaries: usize,
    pub writer_failure: Option<String>,
    /// Sinkless replay confirms a logical prefix; this flag does not assert a physical commit.
    pub prefix_confirmed: bool,
}

impl Kernel<'_> {
    pub fn read_economic_report(&self) -> Result<EconomicReport, KernelError> {
        let at = self.state.last_decision_at;
        let mut marks = BTreeMap::new();
        for lane in &self.lanes {
            let bar = lane.feed.m1.bars.iter().rev().find(|row| {
                at.is_some_and(|cut| {
                    row.available_at <= cut && row.bar.close_time().is_ok_and(|close| close <= cut)
                })
            });
            marks.insert(
                lane.symbol(),
                bar.map(|row| (row.bar.close, row.available_at)),
            );
        }
        for (&symbol, &quote) in &self.current_marks {
            marks.insert(symbol, Some(quote));
        }
        let prices = marks
            .iter()
            .map(|(symbol, value)| (*symbol, value.map(|(price, _)| price)))
            .collect();
        let init = self.config.policies.risk.shadow_equity_init;
        let account = read_account_by_symbol(&self.state, init, &prices)
            .map_err(|error| KernelError::Campaign(error.to_string()))?;
        let net = account
            .equity
            .map(|equity| equity.checked_sub(init))
            .transpose()
            .map_err(|error| KernelError::Campaign(error.to_string()))?;
        let confirmed = self.confirmation();
        Ok(EconomicReport {
            schema: "crypto.v3.native_economics.v1".into(),
            as_of_us: self
                .current_marks
                .values()
                .map(|(_, at)| at.0)
                .max()
                .or(at.map(|at| at.0)),
            equity_init_e16: init.0.to_string(),
            wallet_e16: account.wallet.0.to_string(),
            realized_e16: account.realized.0.to_string(),
            fees_e16: account.fees.0.to_string(),
            funding_e16: account.funding.0.to_string(),
            unrealized_e16: account.unrealized.map(|value| value.0.to_string()),
            equity_e16: account.equity.map(|value| value.0.to_string()),
            net_e16: net.map(|value| value.0.to_string()),
            funding_settlements: account.funding_settlements,
            funding_fallback_settlements: account.funding_fallback_settlements,
            open_campaigns: account.open_campaigns,
            campaigns_seen: self.state.campaigns.len() as u64,
            marks: marks
                .into_iter()
                .map(|(symbol, value)| EconomicMark {
                    symbol,
                    price_e8: value.map(|(price, _)| price.0.to_string()),
                    available_at_us: value.map(|(_, at)| at.0),
                    open_qty_e8: account
                        .open_qty
                        .get(&symbol)
                        .map_or(0, |qty| qty.0)
                        .to_string(),
                })
                .collect(),
            mark_basis: if self.current_marks.is_empty() {
                "LAST_1M_ADMITTED_AT_COMPLETED_CUT"
            } else {
                "CURRENT_PUBLIC_MARK"
            }
            .into(),
            chain_seq: confirmed.chain_seq,
            chain_head: confirmed.chain_head.to_hex(),
            prefix_confirmed: confirmed.failed.is_none()
                && confirmed.queued_rows == 0
                && confirmed.pending_boundaries == 0
                && confirmed.chain_head == self.chain().head()
                && confirmed.chain_seq == self.chain().count(),
            queued_rows: confirmed.queued_rows,
            pending_boundaries: confirmed.pending_boundaries,
            writer_failure: confirmed.failed,
        })
    }
}
