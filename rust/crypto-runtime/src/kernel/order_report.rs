//! Bounded reads of retained native increase orders; no quote, fill or risk decision is made.
//! Quote inputs describe the completed cut, not the action of the last attempted order tick.
use crypto_domain::num::Ts;
use crypto_domain::shadow::OrderState;
use crypto_domain::symbol::{Side, Symbol};
use serde::{Deserialize, Serialize};

use super::state::StageOrder;
use super::{Kernel, KernelError};

// Unverified initial resource policy: serialized selected rows, not trading thresholds.
pub const MAX_ORDER_REPORT_ROWS: usize = 128;
pub const MAX_ORDER_REPORT_BYTES: usize = 256 << 10;
pub const MAX_ORDER_REPORT_ROW_BYTES: usize = 8 << 10;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct OrderQuoteInputs {
    pub basis: String,
    pub bid_e8: Option<String>,
    pub ask_e8: Option<String>,
    pub last_trade_e8: Option<String>,
    pub minute_open_us: Option<i64>,
    pub minute_close_us: Option<i64>,
    pub minute_available_at_us: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NativeOrderObservation {
    pub intent_hash: String,
    pub approval_intent_hash: String,
    pub approval_id: Option<String>,
    pub campaign_id: String,
    pub symbol: Symbol,
    pub side: Side,
    pub state: OrderState,
    pub created_at_us: i64,
    pub posted_at_us: i64,
    pub resting_since_us: i64,
    pub resting_px_e8: Option<String>,
    pub target_qty_e8: String,
    pub booked_qty_e8: String,
    pub emergency_px_e8: String,
    pub price_bound_e8: String,
    pub cap_px_e8: String,
    pub room_limit_px_e8: String,
    pub tick_e8: String,
    pub post_only: bool,
    pub peg_to_best: bool,
    pub time_box_end_us: i64,
    pub cancel_requested_at_us: Option<i64>,
    pub cancel_outcome: Option<OrderState>,
    pub pending_cancel: bool,
    pub recorded_fills: usize,
    pub consumed_fills: usize,
    pub funding_hold: bool,
    pub terminal_source_pending: bool,
    pub quote_inputs_at_completed_cut: Option<OrderQuoteInputs>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct NativeOrderReport {
    pub schema: String,
    pub scope: String,
    pub as_of_us: Option<i64>,
    pub total_orders: usize,
    pub truncated_orders: usize,
    pub pending_reduce_orders: usize,
    pub resting_reduce_orders: usize,
    pub max_rows: usize,
    pub max_row_bytes: usize,
    pub max_rows_bytes: usize,
    pub rows_bytes: usize,
    pub rows: Vec<NativeOrderObservation>,
    pub chain_seq: u64,
    pub chain_head: String,
    pub queued_rows: usize,
    pub pending_boundaries: usize,
    pub writer_failed: bool,
    /// Sinkless replay confirms a logical prefix, not a physical ledger commit.
    pub prefix_confirmed: bool,
}

impl Kernel<'_> {
    pub fn read_order_report(&self) -> Result<NativeOrderReport, KernelError> {
        let at = self.state.last_decision_at;
        let mut rows = Vec::new();
        let mut rows_bytes = 0;
        for order in self.state.orders.values().take(MAX_ORDER_REPORT_ROWS) {
            let row = self.read_order_observation(order, at);
            let size = serde_json::to_vec(&row)
                .map_err(|error| KernelError::Ledger(format!("order report: {error}")))?
                .len();
            if size > MAX_ORDER_REPORT_ROW_BYTES || size > MAX_ORDER_REPORT_BYTES - rows_bytes {
                break;
            }
            rows_bytes += size;
            rows.push(row);
        }
        let confirmed = self.confirmation();
        Ok(NativeOrderReport {
            schema: "crypto.v3.native_order_report.v1".into(),
            scope: "RETAINED_NATIVE_INCREASE_ORDERS; CURRENT_CUT_INPUTS_NOT_LAST_TICK_ACTION"
                .into(),
            as_of_us: at.map(|at| at.0),
            total_orders: self.state.orders.len(),
            truncated_orders: self.state.orders.len() - rows.len(),
            pending_reduce_orders: self.state.exits.len(),
            resting_reduce_orders: self.state.tactical.len(),
            max_rows: MAX_ORDER_REPORT_ROWS,
            max_row_bytes: MAX_ORDER_REPORT_ROW_BYTES,
            max_rows_bytes: MAX_ORDER_REPORT_BYTES,
            rows_bytes,
            rows,
            chain_seq: confirmed.chain_seq,
            chain_head: confirmed.chain_head.to_hex(),
            prefix_confirmed: confirmed.failed.is_none()
                && confirmed.queued_rows == 0
                && confirmed.pending_boundaries == 0
                && confirmed.chain_head == self.chain().head()
                && confirmed.chain_seq == self.chain().count(),
            queued_rows: confirmed.queued_rows,
            pending_boundaries: confirmed.pending_boundaries,
            writer_failed: confirmed.failed.is_some(),
        })
    }

    fn read_order_observation(&self, stage: &StageOrder, at: Option<Ts>) -> NativeOrderObservation {
        let order = &stage.order;
        let body = &order.intent().body;
        let policy = order.limit_policy();
        let closing = order.closing();
        NativeOrderObservation {
            intent_hash: order.intent_hash().to_hex(),
            approval_intent_hash: stage.approval_intent_hash.to_hex(),
            approval_id: body.approval_id.map(|id| id.to_string()),
            campaign_id: stage.campaign_id.to_string(),
            symbol: stage.symbol,
            side: order.side(),
            state: order.state(),
            created_at_us: body.created_at.0,
            posted_at_us: stage.posted_at.0,
            resting_since_us: order.resting_since().0,
            resting_px_e8: order.resting_px().map(|px| px.0.to_string()),
            target_qty_e8: order.target().0.to_string(),
            booked_qty_e8: order.booked().0.to_string(),
            emergency_px_e8: order.emergency_px().0.to_string(),
            price_bound_e8: policy.price_bound().0.to_string(),
            cap_px_e8: policy.cap_px.0.to_string(),
            room_limit_px_e8: policy.room_limit_px.0.to_string(),
            tick_e8: self.config.tick.0.to_string(),
            post_only: policy.post_only,
            peg_to_best: policy.peg_to_best,
            time_box_end_us: policy.time_box_end.0,
            cancel_requested_at_us: closing.map(|closing| closing.requested_at.0),
            cancel_outcome: closing.map(|closing| closing.outcome),
            pending_cancel: stage.pending_cancel,
            recorded_fills: order.fills().len(),
            consumed_fills: stage.consumed_fills,
            funding_hold: self.state.funding_holds.contains_key(&stage.campaign_id),
            terminal_source_pending: self.state.has_terminal_source_pending(stage.symbol),
            quote_inputs_at_completed_cut: at.map(|at| self.read_order_quote_inputs(stage, at)),
        }
    }

    fn read_order_quote_inputs(&self, stage: &StageOrder, at: Ts) -> OrderQuoteInputs {
        let lane = self.lanes.iter().find(|lane| lane.symbol() == stage.symbol);
        let book = lane.and_then(|lane| lane.read_market(at).book);
        let minute = lane
            .and_then(|lane| lane.feed.m1.bars.last())
            .filter(|row| {
                row.available_at <= at && row.bar.close_time().is_ok_and(|close| close <= at)
            });
        let quote = book.and_then(|book| book.best_quote());
        OrderQuoteInputs {
            basis: if book.is_some() {
                "BOOK"
            } else if minute.is_some() {
                "LAST_1M_CLOSE"
            } else {
                "EMERGENCY_PX_FALLBACK"
            }
            .into(),
            bid_e8: quote.map(|(bid, _)| bid.0.to_string()),
            ask_e8: quote.map(|(_, ask)| ask.0.to_string()),
            last_trade_e8: book.is_none().then(|| {
                minute
                    .map_or(stage.order.emergency_px(), |row| row.bar.close)
                    .0
                    .to_string()
            }),
            minute_open_us: minute.map(|row| row.bar.open_time.0),
            minute_close_us: minute.and_then(|row| row.bar.close_time().ok().map(|close| close.0)),
            minute_available_at_us: minute.map(|row| row.available_at.0),
        }
    }
}
