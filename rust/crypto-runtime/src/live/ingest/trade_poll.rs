//! Bounded actual HTTP page lineage. Only a short terminal page proves query-start coverage.
use super::*;
use crate::live::census::CensusSource;
use crate::live::normalize::MarketPayload;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AggTradePageReceipt {
    pub from_id: Option<u64>,
    pub first_id: Option<u64>,
    pub last_id: Option<u64>,
    pub row_count: usize,
    pub requested_at: Ts,
    pub received_at: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AggTradePollReceipt {
    pub limit: u16,
    pub pages: Vec<AggTradePageReceipt>,
}

impl AggTradePollReceipt {
    pub fn validate(
        &self,
        frames: &[DecodedFrame],
        symbol: Symbol,
        poll_at: Ts,
        policy: &LivePolicy,
    ) -> Result<Option<Ts>, LiveError> {
        let refuse = || LiveError::frame("invalid aggregate trade poll receipt");
        if self.limit == 0
            || self.limit > crate::live::endpoint::AGG_TRADES_MAX_LIMIT
            || self.limit != policy.rest_poll.agg_trades_limit
            || self.pages.is_empty()
            || self.pages.len() > usize::from(policy.rest_poll.agg_trades_max_pages)
        {
            return Err(refuse());
        }
        let mut offset = 0usize;
        let mut previous: Option<&AggTradePageReceipt> = None;
        let mut prior_id = None;
        for (index, page) in self.pages.iter().enumerate() {
            if page.row_count > usize::from(self.limit)
                || (index + 1 < self.pages.len() && page.row_count != usize::from(self.limit))
                || page.requested_at > page.received_at
                || page.received_at > poll_at
                || previous.is_some_and(|prev| page.requested_at < prev.received_at)
                || page.last_id == Some(u64::MAX)
            {
                return Err(refuse());
            }
            if let Some(prev) = previous {
                let next = prev
                    .last_id
                    .and_then(|id| id.checked_add(1))
                    .ok_or_else(refuse)?;
                if page.from_id != Some(next) {
                    return Err(refuse());
                }
            }
            let end = offset.checked_add(page.row_count).ok_or_else(refuse)?;
            let rows = frames.get(offset..end).ok_or_else(refuse)?;
            if page.first_id != rows.first().and_then(|f| f.venue_seq)
                || page.last_id != rows.last().and_then(|f| f.venue_seq)
                || (page.row_count != 0 && page.from_id.is_some() && page.first_id != page.from_id)
            {
                return Err(refuse());
            }
            for frame in rows {
                let MarketPayload::AggTrade(trade) = &frame.payload else {
                    return Err(refuse());
                };
                if frame.symbol != symbol
                    || frame.source != CensusSource::Rest(RestEndpoint::AggTrades)
                    || frame.received_at != page.received_at
                    || frame.venue_seq != Some(trade.id)
                    || frame.source_event_time != Some(trade.trade_time)
                    || trade.trade_time > frame.received_at
                    || prior_id.is_some_and(|id: u64| id.checked_add(1) != Some(trade.id))
                {
                    return Err(refuse());
                }
                prior_id = Some(trade.id);
            }
            offset = end;
            previous = Some(page);
        }
        if offset != frames.len() {
            return Err(refuse());
        }
        let final_page = previous.ok_or_else(refuse)?;
        if final_page.row_count == usize::from(self.limit)
            && self.pages.len() != usize::from(policy.rest_poll.agg_trades_max_pages)
        {
            return Err(refuse());
        }
        Ok((final_page.row_count < usize::from(self.limit)).then_some(final_page.requested_at))
    }
}
