//! Bounded original package observations from the existing single-run observer.
use std::collections::BTreeMap;
use std::io::{self, Write};

use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use crypto_runtime::chain::DurableTransition;
use serde::Serialize;

// Unverified initial observation budgets; no admission or trading policy depends on these.
const MAX_ROWS: usize = 4096;
const MAX_ROW_BYTES: usize = 64 << 10;
const MAX_ROWS_BYTES: usize = 2 << 20;

#[derive(Serialize)]
pub(super) struct PackageTrace {
    schema: &'static str,
    scope: &'static str,
    max_rows: usize,
    max_row_bytes: usize,
    max_rows_bytes: usize,
    rows_seen: usize,
    truncated_rows: usize,
    oversized_rows: usize,
    serialization_failed_rows: usize,
    counter_overflowed: bool,
    rows_bytes: usize,
    schema_counts: BTreeMap<&'static str, usize>,
    rows: Vec<serde_json::Value>,
}

#[derive(Serialize)]
struct Observation<'a> {
    kind: DurableTransitionKind,
    decision_at_us: i64,
    available_at_us: i64,
    payload: &'a serde_json::Value,
}

impl PackageTrace {
    pub(super) fn new() -> Self {
        Self {
            schema: "crypto.v3.native_package_trace.v1",
            scope: "ORIGINAL_PACKAGE_EVALUATED_PAYLOADS; BOUNDED_OBSERVER; NO_INFERRED_CAUSE",
            max_rows: MAX_ROWS,
            max_row_bytes: MAX_ROW_BYTES,
            max_rows_bytes: MAX_ROWS_BYTES,
            rows_seen: 0,
            truncated_rows: 0,
            oversized_rows: 0,
            serialization_failed_rows: 0,
            counter_overflowed: false,
            rows_bytes: 0,
            schema_counts: BTreeMap::new(),
            rows: Vec::new(),
        }
    }

    pub(super) fn record(&mut self, at: Ts, rows: &[DurableTransition]) {
        for row in rows
            .iter()
            .filter(|row| row.kind == DurableTransitionKind::PackageEvaluated)
        {
            let name = match row
                .payload
                .get("schema")
                .and_then(serde_json::Value::as_str)
            {
                Some("crypto.v3.package_decision.v1") => "crypto.v3.package_decision.v1",
                Some("crypto.v3.package_review.v1") => "crypto.v3.package_review.v1",
                Some("crypto.v3.package_entry.v1") => "crypto.v3.package_entry.v1",
                Some("crypto.v3.package_candidate_rejection.v1") => {
                    "crypto.v3.package_candidate_rejection.v1"
                }
                Some("crypto.v3.package_readiness.v1") => "crypto.v3.package_readiness.v1",
                Some("crypto.v3.package_management.v3") => "crypto.v3.package_management.v3",
                Some("crypto.v3.package_emergency.v1") => "crypto.v3.package_emergency.v1",
                _ => "OTHER_OR_MISSING_SCHEMA",
            };
            let count = self.schema_counts.entry(name).or_default();
            self.counter_overflowed |= *count == usize::MAX || self.rows_seen == usize::MAX;
            *count = count.saturating_add(1);
            self.rows_seen = self.rows_seen.saturating_add(1);
            if self.rows.len() >= MAX_ROWS || self.rows_bytes >= MAX_ROWS_BYTES {
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            }
            let observed = Observation {
                kind: row.kind,
                decision_at_us: at.0,
                available_at_us: row.available_at.0,
                payload: &row.payload,
            };
            let mut size = RowSizer {
                bytes: 0,
                exceeded: false,
            };
            if serde_json::to_writer(&mut size, &observed).is_err() {
                if size.exceeded {
                    self.oversized_rows = self.oversized_rows.saturating_add(1);
                } else {
                    self.serialization_failed_rows =
                        self.serialization_failed_rows.saturating_add(1);
                }
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            }
            if size.bytes > MAX_ROWS_BYTES - self.rows_bytes {
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            }
            match serde_json::to_value(observed) {
                Ok(value) => {
                    self.rows_bytes += size.bytes;
                    self.rows.push(value);
                }
                Err(_) => {
                    self.serialization_failed_rows =
                        self.serialization_failed_rows.saturating_add(1);
                    self.truncated_rows = self.truncated_rows.saturating_add(1);
                }
            }
        }
    }
}

struct RowSizer {
    bytes: usize,
    exceeded: bool,
}
impl Write for RowSizer {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if bytes.len() > MAX_ROW_BYTES - self.bytes {
            self.exceeded = true;
            return Err(io::Error::other(
                "package trace row exceeds observation budget",
            ));
        }
        self.bytes += bytes.len();
        Ok(bytes.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}
