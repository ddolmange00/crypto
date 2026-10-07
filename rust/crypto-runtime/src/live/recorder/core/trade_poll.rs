//! R9 query coverage belongs to the dequeued batch, never to the transport's tentative cursor.
use super::*;
use crate::live::ingest::AggTradePollReceipt;

pub(super) struct PreparedTradePoll {
    symbol: Symbol,
    covered_through: Option<Ts>,
    expected_last: Option<u64>,
    gaps_before: u64,
    terminal_empty_at: Option<Ts>,
}

impl RecorderCore {
    pub(super) fn prepare_trade_poll(
        &self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        frames: &[DecodedFrame],
        receipt: Option<&AggTradePollReceipt>,
        at: Ts,
    ) -> Result<Option<PreparedTradePoll>, LiveError> {
        if endpoint != RestEndpoint::AggTrades {
            return if receipt.is_none() {
                Ok(None)
            } else {
                Err(LiveError::frame(
                    "trade query receipt belongs to another endpoint",
                ))
            };
        }
        let receipt = receipt.ok_or_else(|| LiveError::frame("R9 query receipt missing"))?;
        let covered_through = receipt.validate(frames, symbol, at, self.census.read_policy())?;
        let before = self.trades.get(&symbol).and_then(|b| b.read_last_id());
        let expected_last = frames.last().and_then(|f| f.venue_seq).or(before);
        // A recent-tail request may overlap consumed IDs, but cannot prove an omitted prefix.
        // An empty page needs the exact next known ID; an unanchored empty tail proves nothing
        // about an already open native trade minute.
        let joins_cursor = match before {
            None => true,
            Some(last) => {
                let next = last
                    .checked_add(1)
                    .ok_or_else(|| LiveError::frame("trade query cursor exhausted"))?;
                match frames.first().and_then(|f| f.venue_seq) {
                    Some(first) => first <= next && expected_last.is_some_and(|id| id >= last),
                    None => receipt
                        .pages
                        .first()
                        .is_some_and(|p| p.from_id == Some(next)),
                }
            }
        };
        Ok(Some(PreparedTradePoll {
            symbol,
            covered_through: covered_through.filter(|_| joins_cursor),
            expected_last,
            gaps_before: self.counters.trade_gaps,
            terminal_empty_at: receipt
                .pages
                .last()
                .filter(|p| p.row_count == 0)
                .map(|p| p.received_at),
        }))
    }

    pub(super) fn apply_trade_poll_coverage(
        &mut self,
        prepared: Option<PreparedTradePoll>,
    ) -> Result<(), LiveError> {
        let Some(prepared) = prepared else {
            return Ok(());
        };
        let builder = self
            .trades
            .entry(prepared.symbol)
            .or_insert_with(|| TradeMinuteBuilder::new(prepared.symbol));
        builder.require_poll_coverage();
        let Some(through) = prepared.covered_through else {
            return Ok(());
        };
        if self.counters.trade_gaps != prepared.gaps_before {
            return Ok(());
        }
        if builder.read_last_id() != prepared.expected_last {
            return Err(LiveError::frame("trade query consumed cursor differs"));
        }
        if let (Some(received), Some(last_trade)) =
            (prepared.terminal_empty_at, builder.read_last_trade_time())
            && received
                >= last_trade.checked_add(crate::live::endpoint::AGG_TRADES_HISTORY_WINDOW)?
        {
            // A successful but empty expired query may have omitted unavailable history.
            return Ok(());
        }
        builder.record_poll_coverage(through)
    }
}
