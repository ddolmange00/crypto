//! Claim the already prepared transport generations without mutating market owners.
use std::collections::BTreeMap;

use crate::live::endpoint::WsRoute;
use crate::live::error::LiveError;
use crate::live::recorder::core::RecorderCore;
use crypto_domain::num::Ts;

#[derive(Default)]
pub(super) struct TransportClaim {
    claimed: bool,
}

impl TransportClaim {
    pub(super) fn new() -> Self {
        Self::default()
    }

    pub(super) fn claim(
        &mut self,
        core: &RecorderCore,
        seeds: &BTreeMap<WsRoute, u64>,
        transport_observed: bool,
        started_at: Ts,
        at: Ts,
    ) -> Result<BTreeMap<WsRoute, u64>, LiveError> {
        core.last_decision_position_checked()?;
        if self.claimed
            || transport_observed
            || at < started_at
            || at < core.read_observed_through()
        {
            return Err(LiveError::frame(
                "prepared recovery transport already used or clock regressed",
            ));
        }
        for route in WsRoute::ALL {
            let seed = seeds
                .get(&route)
                .ok_or_else(|| LiveError::frame("prepared transport lane missing"))?;
            if seed.checked_add(1) != core.ws_epoch(route) {
                return Err(LiveError::frame("prepared transport epoch changed"));
            }
        }
        if seeds[&WsRoute::Public].checked_add(1) != Some(core.books().read_connection_floor()) {
            return Err(LiveError::frame("prepared public book generation changed"));
        }
        self.claimed = true;
        Ok(seeds.clone())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::live::ingest::IngestInput;
    use crate::live::policy::LivePolicy;
    use crate::live::recorder::RecorderPolicy;
    use crate::live::recorder::context::ContextRow;
    use crate::live::recorder::core::RollupSink;
    use crate::live::recorder::decision_sink::IngestSequenceSink;
    use crate::live::rollup::TradeMinute;
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_domain::symbol::Symbol;
    use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow};
    use crypto_store::tape::TapeRecord;
    use std::collections::BTreeSet;

    const START: Ts = Ts(120_000_000);

    fn prepared() -> (RecorderCore, BTreeMap<WsRoute, u64>) {
        let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), Ts(0));
        let seeds = core.prepare_transport_restart(START).unwrap();
        (core, seeds)
    }

    fn snapshot(core: &RecorderCore) -> Vec<u8> {
        serde_json::to_vec(
            &core
                .capture_snapshot_checked(
                    START,
                    SnapshotLimits {
                        max_entries: 10_000,
                        max_string_bytes: 100_000,
                    },
                )
                .unwrap(),
        )
        .unwrap()
    }

    #[test]
    fn claim_preserves_prepared_native_owners_and_is_consumed_once() {
        let (core, seeds) = prepared();
        let before = snapshot(&core);
        let mut claim = TransportClaim::new();
        assert_eq!(
            claim.claim(&core, &seeds, false, START, START).unwrap(),
            seeds
        );
        assert!(claim.claim(&core, &seeds, false, START, START).is_err());
        assert_eq!(snapshot(&core), before);
        assert!(
            WsRoute::ALL
                .into_iter()
                .all(|route| core.ws_epoch(route) == Some(seeds[&route] + 1))
        );
    }

    #[test]
    fn regressed_clock_and_missing_lane_do_not_consume_claim() {
        let (core, seeds) = prepared();
        let before = snapshot(&core);
        let mut claim = TransportClaim::default();
        assert!(
            claim
                .claim(&core, &seeds, false, START, Ts(START.0 - 1))
                .is_err()
        );
        for route in WsRoute::ALL {
            let mut incomplete = seeds.clone();
            incomplete.remove(&route);
            assert!(
                claim
                    .claim(&core, &incomplete, false, START, START)
                    .is_err()
            );
        }
        assert_eq!(
            claim.claim(&core, &seeds, false, START, START).unwrap(),
            seeds
        );
        assert_eq!(snapshot(&core), before);
    }

    #[test]
    fn actual_same_epoch_connection_still_refuses_a_transport_claim() {
        let (mut core, seeds) = prepared();
        let mut sink = NoOutput::default();
        core.apply_input(
            IngestInput::WsConnected {
                route: WsRoute::Public,
                epoch: seeds[&WsRoute::Public] + 1,
                pairs: BTreeSet::new(),
                at: START,
            },
            &mut sink,
        )
        .unwrap();
        assert_eq!(sink.attempts, 0);
        assert_eq!(core.counters().ws_connects, 1);
        assert_eq!(
            core.ws_epoch(WsRoute::Public),
            Some(seeds[&WsRoute::Public] + 1)
        );
        let before = snapshot(&core);
        assert!(
            TransportClaim::new()
                .claim(&core, &seeds, true, START, START)
                .is_err()
        );
        assert_eq!(snapshot(&core), before);
    }

    #[derive(Default)]
    struct NoOutput {
        attempts: usize,
    }

    impl NoOutput {
        fn reject<T>(&mut self) -> Result<T, LiveError> {
            self.attempts += 1;
            Err(LiveError::frame("transport fixture forbids output"))
        }
    }

    impl IngestSequenceSink for NoOutput {
        fn allocate_ingest_sequence(&mut self, _: u64, _: Ts) -> Result<u64, LiveError> {
            self.reject()
        }
    }

    impl RollupSink for NoOutput {
        fn write_ahead(&mut self, _: &TapeRecord) -> Result<(), LiveError> {
            self.reject()
        }
        fn record_bar(&mut self, _: Symbol, _: BarRow) -> Result<(), LiveError> {
            self.reject()
        }
        fn record_mark(&mut self, _: Symbol, _: MarkRow) -> Result<(), LiveError> {
            self.reject()
        }
        fn record_trade_minute(&mut self, _: Symbol, _: TradeMinute) -> Result<(), LiveError> {
            self.reject()
        }
        fn record_open_interest(&mut self, _: Symbol, _: OpenInterestRow) -> Result<(), LiveError> {
            self.reject()
        }
        fn record_premium(&mut self, _: Symbol, _: PremiumRow) -> Result<(), LiveError> {
            self.reject()
        }
        fn record_context(&mut self, _: ContextRow) -> Result<(), LiveError> {
            self.reject()
        }
        fn release_due(&mut self, _: Ts) -> Result<(), LiveError> {
            self.reject()
        }
    }
}
