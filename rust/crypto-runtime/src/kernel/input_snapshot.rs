//! Trigger/execution inputs and kernel audit owners at a completed cut. This is a component of
//! full recovery; the same-cut driver history, cost/context producers and books are still required.
use super::quarantine::QuarantineBookSnapshot;
use super::symbol::snapshot::SymbolInputSnapshot;
use super::*;
use crate::funnel::FunnelLedgerSnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KernelInputSnapshot {
    pub schema: String,
    pub run_key: RunKey,
    pub captured_at: Ts,
    pub symbols: Vec<SymbolInputSnapshot>,
    pub btc_states: Vec<BtcZoneState>,
    pub quarantine: QuarantineBookSnapshot,
    pub funnel: FunnelLedgerSnapshot,
    /// Older artifacts have no current-candidate evidence; empty means unobserved.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub scenario_evaluations: Vec<super::scenario_observation::ScenarioEvaluation>,
}

fn refuse(error: impl std::fmt::Display) -> KernelError {
    KernelError::Batch(format!("kernel input snapshot: {error}"))
}

impl Kernel<'_> {
    pub fn capture_input_snapshot(&self, at: Ts) -> Result<KernelInputSnapshot, KernelError> {
        self.validate_snapshot_cut(at)?;
        Ok(KernelInputSnapshot {
            schema: "crypto.v3.KernelInputSnapshot.v1".into(),
            run_key: self.config.run_key,
            captured_at: at,
            symbols: self
                .lanes
                .iter()
                .map(|l| l.capture_input_snapshot(self.config.venue, at))
                .collect::<Result<_, _>>()?,
            btc_states: self.btc_states.clone(),
            quarantine: self.quarantine.capture_snapshot(),
            funnel: self.funnel.capture_snapshot(),
            scenario_evaluations: self.scenario_evaluations.clone(),
        })
    }

    /// Validate all symbol and audit sections before replacing any state. No quarantine, input
    /// capability, cursor or violation is reset as a side effect of checkpoint assembly.
    pub fn restore_input_snapshot_checked(
        &mut self,
        s: KernelInputSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), KernelError> {
        self.validate_snapshot_cut(at)?;
        if s.schema != "crypto.v3.KernelInputSnapshot.v1"
            || s.run_key != self.config.run_key
            || s.captured_at != at
            || s.symbols.len() != self.lanes.len()
            || s.symbols.len() > limits.max_entries
            || s.btc_states.len() > limits.max_entries
        {
            return Err(refuse("schema/run/cut/allocation differs"));
        }
        if !s
            .btc_states
            .iter()
            .all(|b| crypto_domain::level::is_scenario_tf(b.stf) && b.available_at <= at)
            || !s
                .btc_states
                .windows(2)
                .all(|w| w[0].available_at <= w[1].available_at)
        {
            return Err(refuse("BTC state time/TF/order differs"));
        }
        let quarantine = s.quarantine.restore_checked(limits).map_err(refuse)?;
        super::scenario_observation::validate_snapshot(
            &s.scenario_evaluations,
            at,
            limits,
            &self
                .lanes
                .iter()
                .map(|lane| lane.symbol())
                .collect::<Vec<_>>(),
        )
        .map_err(refuse)?;
        let funnel = s.funnel.restore_checked(limits).map_err(refuse)?;
        let mut symbols = Vec::with_capacity(s.symbols.len());
        for (saved, lane) in s.symbols.into_iter().zip(&self.lanes) {
            if saved.symbol != lane.symbol() {
                return Err(refuse("symbol order differs"));
            }
            if !saved.market.cursors.iter().all(|c| {
                self.state
                    .capabilities
                    .get(&(Some(saved.symbol), c.capability))
                    == Some(&c.state)
            }) {
                return Err(refuse("market capability differs from decision owner"));
            }
            symbols.push(lane.prepare_input_snapshot(saved, self.config.venue, at, limits)?);
        }
        for (lane, prepared) in self.lanes.iter_mut().zip(symbols) {
            lane.apply_input_snapshot(prepared);
        }
        self.btc_states = s.btc_states;
        self.quarantine = quarantine;
        self.funnel = funnel;
        self.scenario_evaluations = s.scenario_evaluations;
        Ok(())
    }
}
