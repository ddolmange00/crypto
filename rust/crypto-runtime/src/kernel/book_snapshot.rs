//! Component checkpoint for all symbol map/LSM/scenario books. The eventual full checkpoint
//! must also restore matching history/feeds/context/decision owners and authenticate its bytes.
use super::*;
use crate::replay::driver::book_snapshot::DriverBooksSnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KernelBooksSnapshot {
    pub schema: String,
    pub run_key: RunKey,
    pub captured_at: Ts,
    pub books: Vec<DriverBooksSnapshot>,
}

fn refuse(detail: impl std::fmt::Display) -> KernelError {
    KernelError::Campaign(format!("kernel books snapshot: {detail}"))
}

impl Kernel<'_> {
    pub(super) fn validate_snapshot_cut(&self, at: Ts) -> Result<(), KernelError> {
        self.ledger.capture_snapshot(self.config.run_key, at)?;
        if self
            .last_decision_at
            .map_or(at != self.config.genesis_at, |t| t != at)
        {
            return Err(refuse("not at the completed kernel cut"));
        }
        Ok(())
    }
    pub fn capture_books_snapshot(&self, at: Ts) -> Result<KernelBooksSnapshot, KernelError> {
        self.validate_snapshot_cut(at)?;
        Ok(KernelBooksSnapshot {
            schema: "crypto.v3.KernelBooksSnapshot.v1".into(),
            run_key: self.config.run_key,
            captured_at: at,
            books: self
                .lanes
                .iter()
                .map(|l| l.driver.capture_books_snapshot(at))
                .collect::<Result<_, _>>()?,
        })
    }
    /// Validate every symbol first. A bad later lane cannot partially replace earlier books.
    /// This component import neither repairs failed writers nor restores missing input owners.
    pub fn restore_books_snapshot_checked(
        &mut self,
        s: KernelBooksSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), KernelError> {
        self.validate_snapshot_cut(at)?;
        if s.schema != "crypto.v3.KernelBooksSnapshot.v1"
            || s.run_key != self.config.run_key
            || s.captured_at != at
            || s.books.len() != self.lanes.len()
            || s.books.len() > limits.max_entries
        {
            return Err(refuse("schema/run/cut/symbol count differs"));
        }
        let mut prepared = Vec::with_capacity(s.books.len());
        for (saved, lane) in s.books.into_iter().zip(&self.lanes) {
            if saved.symbol != lane.symbol() {
                return Err(refuse("symbol order differs"));
            }
            for entry in &saved.scenario.cards {
                if let Some(pin) = &entry.card.pin.package {
                    self.state
                        .package_registry
                        .fetch_pinned(pin)
                        .map_err(refuse)?;
                }
            }
            prepared.push(lane.driver.prepare_books_snapshot(saved, at, limits)?);
        }
        for (lane, state) in self.lanes.iter_mut().zip(prepared) {
            lane.driver.apply_books_snapshot(state);
        }
        Ok(())
    }
}
