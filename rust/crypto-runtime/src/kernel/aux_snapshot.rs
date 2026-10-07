//! Same-cut auxiliary driver owners. Preparation is all-symbol atomic; full boot recovery also
//! needs books, history, input/decision state, immutable context and authenticated artifact cuts.
use super::*;
use crate::replay::driver::aux_snapshot::DriverAuxSnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KernelAuxSnapshot {
    pub schema: String,
    pub run_key: RunKey,
    pub captured_at: Ts,
    pub symbols: Vec<DriverAuxSnapshot>,
}

impl Kernel<'_> {
    pub fn capture_aux_snapshot(&self, at: Ts) -> Result<KernelAuxSnapshot, KernelError> {
        self.validate_snapshot_cut(at)?;
        Ok(KernelAuxSnapshot {
            schema: "crypto.v3.KernelAuxSnapshot.v1".into(),
            run_key: self.config.run_key,
            captured_at: at,
            symbols: self
                .lanes
                .iter()
                .map(|l| l.driver.capture_aux_snapshot(at))
                .collect::<Result<_, _>>()?,
        })
    }

    pub fn restore_aux_snapshot_checked(
        &mut self,
        s: KernelAuxSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), KernelError> {
        self.validate_snapshot_cut(at)?;
        if s.schema != "crypto.v3.KernelAuxSnapshot.v1"
            || s.run_key != self.config.run_key
            || s.captured_at != at
            || s.symbols.len() != self.lanes.len()
            || s.symbols.len() > limits.max_entries
            || s.schema.len() > limits.max_string_bytes
        {
            return Err(KernelError::Batch(
                "auxiliary snapshot schema/run/cut/count differs".into(),
            ));
        }
        let mut entries = s.symbols.len();
        let mut bytes = s.schema.len();
        for symbol in &s.symbols {
            let (count, text) = symbol.allocation_size()?;
            entries = entries
                .checked_add(count)
                .ok_or_else(|| KernelError::Batch("auxiliary entry count overflow".into()))?;
            bytes = bytes
                .checked_add(text)
                .ok_or_else(|| KernelError::Batch("auxiliary string bytes overflow".into()))?;
        }
        if entries > limits.max_entries || bytes > limits.max_string_bytes {
            return Err(KernelError::Batch(
                "aggregate auxiliary allocation bound exceeded".into(),
            ));
        }
        let mut prepared = Vec::with_capacity(s.symbols.len());
        for (saved, lane) in s.symbols.into_iter().zip(&self.lanes) {
            if saved.symbol != lane.symbol() {
                return Err(KernelError::Batch(
                    "auxiliary snapshot symbol order differs".into(),
                ));
            }
            if saved.live_funding.sealed_through.is_some_and(|floor| {
                self.state
                    .funding_settled
                    .get(&saved.symbol)
                    .is_none_or(|selected| floor > *selected)
            }) {
                return Err(KernelError::Batch(
                    "funding retention exceeds selected economic history".into(),
                ));
            }
            prepared.push(lane.driver.prepare_aux_snapshot(saved, at, limits)?);
        }
        for (lane, saved) in self.lanes.iter_mut().zip(prepared) {
            lane.driver.apply_aux_snapshot(saved);
        }
        Ok(())
    }
}
