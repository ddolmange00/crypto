//! Existing archive log as the durable preparation/completion journal. One archive writer lease.
use super::{CheckpointRetirementResult, fail};
use crate::retention::log::{append_retention_record, remove_torn_log_tail, validate_log_bytes};
use crate::retention::{
    RetentionAction, RetentionAppliedRecord, RetentionAuditCursor, RetentionAuditFact,
    RetentionLogSummary, retention_log_path,
};
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::path::Path;
mod state;

pub(super) struct Journal {
    pub prepared: BTreeMap<String, RetentionAppliedRecord>,
    pub removed: BTreeMap<String, RetentionAppliedRecord>,
    pub cancelled: Option<RetentionAppliedRecord>,
    pub cursor: RetentionAuditCursor,
    pub removed_torn_bytes: u64,
    summary: RetentionLogSummary,
    maximum: usize,
}

impl Journal {
    pub fn open(
        root: &Path,
        approved: Digest32,
        maximum: usize,
        now: Ts,
    ) -> CheckpointRetirementResult<Self> {
        if maximum == 0 {
            return Err(fail("retirement journal byte budget is zero"));
        }
        let path = retention_log_path(root);
        let mut bytes = Vec::new();
        match File::open(&path) {
            Ok(file) => {
                file.take(maximum as u64 + 1).read_to_end(&mut bytes)?;
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(error) => return Err(error.into()),
        }
        if bytes.len() > maximum {
            return Err(fail("retirement journal exceeds caller byte budget"));
        }
        let kept = bytes
            .iter()
            .rposition(|b| *b == b'\n')
            .map_or(0, |last| last + 1);
        let summary = validate_log_bytes(&path, &bytes[..kept]).map_err(fail)?;
        let mut out = Self {
            prepared: BTreeMap::new(),
            removed: BTreeMap::new(),
            cancelled: None,
            cursor: RetentionAuditCursor::default(),
            removed_torn_bytes: 0,
            summary,
            maximum,
        };
        let mut plans = BTreeMap::new();
        for line in bytes[..kept].split_inclusive(|b| *b == b'\n') {
            let record: RetentionAppliedRecord =
                serde_json::from_slice(&line[..line.len() - 1]).map_err(fail)?;
            let fact = RetentionAuditFact {
                previous: out.cursor,
                record,
            };
            out.cursor = fact.next_cursor(now).map_err(fail)?;
            let record = fact.record;
            if record.checkpoint_retirement.is_some() {
                state::observe(&mut plans, record)?;
            }
        }
        if plans
            .iter()
            .any(|(plan, state)| *plan != approved && state.is_unfinished())
        {
            return Err(fail("another approved checkpoint retirement is unfinished"));
        }
        if let Some(state) = plans.remove(&approved) {
            out.prepared = state.prepared;
            out.removed = state.removed;
            out.cancelled = state.cancelled;
        }
        if kept != bytes.len() {
            // Same existing writer recovery: only uncommitted trailing bytes, verified prefix first.
            out.removed_torn_bytes = remove_torn_log_tail(root).map_err(fail)?;
        }
        Ok(out)
    }

    pub fn append(
        &mut self,
        root: &Path,
        mut record: RetentionAppliedRecord,
        now: Ts,
    ) -> CheckpointRetirementResult<()> {
        record.prev_sha256 = self.cursor.sha256.to_hex();
        let fact = RetentionAuditFact {
            previous: self.cursor,
            record,
        };
        let next = fact.next_cursor(now).map_err(fail)?;
        if next.end > self.maximum as u64 {
            return Err(fail("retirement journal append exceeds caller byte budget"));
        }
        if !append_retention_record(root, &fact.record, &mut self.summary).map_err(fail)? {
            return Err(fail("retirement attempted duplicate journal append"));
        }
        self.cursor = next;
        Ok(())
    }

    pub fn reserve(
        &self,
        records: &[RetentionAppliedRecord],
        now: Ts,
    ) -> CheckpointRetirementResult<u64> {
        let mut cursor = self.cursor;
        for record in records {
            let mut record = record.clone();
            record.prev_sha256 = cursor.sha256.to_hex();
            cursor = RetentionAuditFact {
                previous: cursor,
                record,
            }
            .next_cursor(now)
            .map_err(fail)?;
        }
        if cursor.end > self.maximum as u64 {
            return Err(fail(
                "retirement preparation/completion exceeds journal budget",
            ));
        }
        Ok(cursor.end - self.cursor.end)
    }
}
