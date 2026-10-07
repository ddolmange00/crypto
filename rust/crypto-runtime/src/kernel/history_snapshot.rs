//! Optional owned-history component. Full recovery still binds immutable context, auxiliary
//! driver owners, decision/books/input state and original ledger/artifact identity at one cut.
use super::*;
use crate::replay::driver::history_snapshot::OwnedHistorySnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KernelOwnedHistorySnapshot {
    pub schema: String,
    pub run_key: RunKey,
    pub captured_at: Ts,
    pub symbols: Vec<OwnedHistorySnapshot>,
}
fn refuse(detail: &str) -> KernelError {
    KernelError::Batch(format!("owned history snapshot: {detail}"))
}
impl Kernel<'_> {
    pub fn capture_owned_history_snapshot(
        &self,
        at: Ts,
    ) -> Result<KernelOwnedHistorySnapshot, KernelError> {
        self.validate_snapshot_cut(at)?;
        Ok(KernelOwnedHistorySnapshot {
            schema: "crypto.v3.KernelOwnedHistorySnapshot.v1".into(),
            run_key: self.config.run_key,
            captured_at: at,
            symbols: self
                .lanes
                .iter()
                .map(|l| l.driver.capture_owned_history_snapshot(at))
                .collect::<Result<_, _>>()?,
        })
    }
    pub fn restore_owned_history_snapshot_checked(
        &mut self,
        s: KernelOwnedHistorySnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), KernelError> {
        self.validate_snapshot_cut(at)?;
        if s.schema != "crypto.v3.KernelOwnedHistorySnapshot.v1"
            || s.run_key != self.config.run_key
            || s.captured_at != at
            || s.symbols.len() != self.lanes.len()
            || s.symbols.len() > limits.max_entries
        {
            return Err(refuse("schema/run/cut/symbol count differs"));
        }
        let mut prepared = Vec::with_capacity(s.symbols.len());
        for (saved, lane) in s.symbols.into_iter().zip(&self.lanes) {
            if saved.symbol != lane.symbol() {
                return Err(refuse("symbol order differs"));
            }
            prepared.push(
                lane.driver
                    .prepare_owned_history_snapshot(saved, at, limits)?,
            );
        }
        for (lane, state) in self.lanes.iter_mut().zip(prepared) {
            lane.driver.apply_owned_history_snapshot(state);
        }
        Ok(())
    }
}
