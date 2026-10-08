//! Startup reads original consumed cursors, then invalidates abandoned transport generations
//! before any evaluation can publish a pre-restart coherent book. No IO or authority change.
use super::*;

impl RecorderCore {
    pub fn validate_run_policy(
        &self,
        live: &LivePolicy,
        policy: &RecorderPolicy,
    ) -> Result<(), LiveError> {
        self.last_decision_position_checked()?;
        live.validate()?;
        if self.census.read_policy() != live
            || &self.policy != policy
            || policy.mark_official_window.0 < 0
            || policy.rollup_close_grace.0 < 0
        {
            return Err(LiveError::frame(
                "recorder startup policy differs from restored owner",
            ));
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn read_policy(&self) -> &RecorderPolicy {
        &self.policy
    }

    /// Last processed aggregate trade ID, never an unconsumed transport-page cursor.
    pub fn read_trade_cursors(&self) -> BTreeMap<Symbol, u64> {
        self.trades
            .iter()
            .filter_map(|(&s, b)| b.read_last_id().map(|id| (s, id)))
            .collect()
    }

    /// Returns each lane's old epoch seed; its first handshake allocates seed+1. Compute all
    /// seeds before mutation, so exhaustion on the second route cannot partly reset the first.
    pub fn prepare_transport_restart(
        &mut self,
        at: Ts,
    ) -> Result<BTreeMap<WsRoute, u64>, LiveError> {
        self.last_decision_position_checked()?;
        if at < self.observed_through
            || self
                .last_decision_position
                .as_ref()
                .is_some_and(|p| p.decision_at > at)
            || self.books.latest_state_at() > at
            || self
                .census
                .latest_observation_at()
                .is_some_and(|seen| seen > at)
            || self.sequencer.peek_next() == u64::MAX
            || self
                .trades
                .values()
                .any(|b| b.read_last_id() == Some(u64::MAX))
        {
            return Err(LiveError::frame(
                "restart precedes observed state or cursor is exhausted",
            ));
        }
        let mut seeds = BTreeMap::new();
        for route in WsRoute::ALL {
            let mut seed = self.ws_epoch(route).unwrap_or(0);
            if route == WsRoute::Public {
                seed = seed.max(self.books.read_connection_floor());
            }
            seed.checked_add(1)
                .ok_or_else(|| LiveError::frame("connection epoch exhausted"))?;
            seeds.insert(route, seed);
        }
        // Prepare only mutable minute owners. Confirmed rows, pending official selections,
        // ratio halves, dedup identities and trade IDs remain owned by their original state.
        // Every fallible preparation finishes before either the market or transport commits.
        let mut samples = self.samples.clone();
        for symbol in CORE_SYMBOLS {
            for source in [MarkSource::MarkWs, MarkSource::MarkSampled] {
                samples
                    .entry((symbol, source))
                    .or_insert_with(|| MarkMinuteBuilder::new(source));
            }
        }
        for builder in samples.values_mut() {
            builder.interrupt_open(at)?;
        }
        let mut trades = self.trades.clone();
        for symbol in CORE_SYMBOLS {
            trades
                .entry(symbol)
                .or_insert_with(|| TradeMinuteBuilder::new(symbol));
        }
        for builder in trades.values_mut() {
            builder.await_catchup(at)?;
        }
        let mut open_interest = self.open_interest.clone();
        for symbol in CORE_SYMBOLS {
            open_interest.entry(symbol).or_default();
        }
        for builder in open_interest.values_mut() {
            builder.interrupt_open(at)?;
        }
        let mut premium = self.premium.clone();
        for symbol in CORE_SYMBOLS {
            premium.entry(symbol).or_default();
        }
        for builder in premium.values_mut() {
            builder.interrupt_open(at)?;
        }
        self.context.interrupt_open_samples(at)?;
        self.samples = samples;
        self.trades = trades;
        self.open_interest = open_interest;
        self.premium = premium;
        for (&route, &seed) in &seeds {
            self.route_epochs.insert(route, seed + 1);
        }
        self.books.disconnect(seeds[&WsRoute::Public] + 1, at);
        // A new handshake resets this diagnostic pu cursor too; clearing now prevents an old
        // late diff from being compared with a new transport epoch before that handshake.
        self.depth_last.clear();
        self.restart_ws_watches(at);
        self.record_observation_time(at);
        Ok(seeds)
    }

    /// A subscription drop belongs to the abandoned process. Retry every public kind without
    /// replacing its deliveries, last-frame time or recovery hysteresis with healthy data.
    pub(super) fn restart_ws_watches(&mut self, at: Ts) {
        self.dropped_ws.clear();
        for symbol in CORE_SYMBOLS {
            for kind in WsStreamKind::ALL {
                self.census.record_watch_started(
                    CensusKey {
                        symbol,
                        source: CensusSource::Ws(kind),
                    },
                    at,
                );
            }
        }
    }
}
