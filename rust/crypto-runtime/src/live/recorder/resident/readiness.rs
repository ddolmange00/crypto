//! Seed facts from the authenticated native owner, using the existing map readiness verdict.
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::Serialize;

use super::{PreparedResident, refuse};
use crate::replay::ReplayError;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ResidentSeedReadiness {
    pub symbol: Symbol,
    pub history_start_us: i64,
    pub seed_at_us: i64,
    pub last_minute_close_us: Option<i64>,
    pub minute_tail_at_seed: bool,
    pub d1_bars: u32,
    pub mo1_bars: u32,
    pub map_status: String,
    pub unread_spans: usize,
}

impl PreparedResident {
    /// Does not step the kernel, change readiness, publish files or consume an original owner.
    pub fn read_seed_readiness(&self) -> Result<Vec<ResidentSeedReadiness>, ReplayError> {
        let books = self
            .books
            .as_ref()
            .ok_or_else(|| refuse("original seed owners already consumed"))?;
        let at = self.genesis.seed_at();
        let mut rows = Vec::with_capacity(books.len());
        for (symbol, book) in books {
            let start = self
                .genesis
                .sources()
                .iter()
                .find(|row| row.symbol == *symbol)
                .map(|row| row.history_start)
                .ok_or_else(|| refuse("original seed source missing"))?;
            let count = |tf| {
                u32::try_from(book.read_closed(tf, start, at).map_or(0, |bars| bars.len()))
                    .map_err(|_| refuse("native seed bar count overflow"))
            };
            let d1_bars = count(Tf::D1)?;
            let mo1_bars = count(Tf::MO1)?;
            let map_status = match crypto_map::blocking::evaluate_mo1_status(
                mo1_bars,
                d1_bars,
                &self.config.policies.map,
            ) {
                Ok(status) => format!("{status:?}"),
                Err(error) => format!("NOT_READY: {error}"),
            };
            rows.push(ResidentSeedReadiness {
                symbol: *symbol,
                history_start_us: start.0,
                seed_at_us: at.0,
                last_minute_close_us: book.latest_minute_close().map(|close| close.0),
                minute_tail_at_seed: book.latest_minute_close() == Some(at),
                d1_bars,
                mo1_bars,
                map_status,
                unread_spans: book.read_unread().len(),
            });
        }
        Ok(rows)
    }
}
