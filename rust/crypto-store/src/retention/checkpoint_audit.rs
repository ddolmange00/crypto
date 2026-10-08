//! Explicit checkpoint replacement proof. Preparation is durable intent, never bytes reclaimed.
//! This is native maintenance metadata, not a Parquet ArchiveJobEntry or trading authority.
use super::{RetentionAction, RetentionAppliedRecord, RetentionClass, SourceRole};
use crate::checkpoint::PackedCheckpointReceipt;
use crypto_domain::canonical::{encode_canonical, tagged_hash};
use crypto_domain::ids::Digest32;
use serde::{Deserialize, Serialize};

pub const CHECKPOINT_REPLACEMENT_POLICY: &str = "crypto.v3.CheckpointPhysicalReplacement.v1";
/// # unverified initial resource bound for one approved maintenance batch; never truncate.
pub const MAX_CHECKPOINT_RETIREMENT_SOURCES: usize = 32;
/// # unverified initial audit-text ceiling; never truncate an operator's cancellation reason.
pub const MAX_CHECKPOINT_CANCELLATION_REASON_BYTES: usize = 512;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CheckpointRetirementApproval {
    pub plan_digest: Digest32,
    pub run_key: Digest32,
    pub ledger_seq: u64,
    pub decision_hash: Digest32,
    pub source_set_digest: Digest32,
    pub source_count: usize,
    /// Canonical original physical root, with slash separators. Never rewritten on cold replay.
    pub checkpoint_root: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CheckpointRetirementProof {
    pub approval: CheckpointRetirementApproval,
    pub receipt: PackedCheckpointReceipt,
    /// Written once, in the first preparation. A crash must not lose the approved source set
    /// when later native checkpoints add new eligible files. Completion never repeats it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub prepared_source_set: Option<Vec<PackedCheckpointReceipt>>,
    /// Whole-plan revocation, with no new filesystem removal or claimed reclaimed bytes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cancellation_reason: Option<String>,
}

pub fn checkpoint_retirement_source_digest(
    receipts: &[PackedCheckpointReceipt],
) -> Result<Digest32, &'static str> {
    if receipts.is_empty()
        || receipts.len() > MAX_CHECKPOINT_RETIREMENT_SOURCES
        || !receipts
            .windows(2)
            .all(|r| r[0].original.path < r[1].original.path)
    {
        return Err("retirement source set is empty, unordered, duplicated or over budget");
    }
    let value = serde_json::to_value(receipts).map_err(|_| "retirement source encoding")?;
    let bytes = encode_canonical(&value).map_err(|_| "retirement source canonical encoding")?;
    Ok(Digest32(tagged_hash(
        "crypto.v3.CheckpointRetirementSources.v1",
        &bytes,
    )))
}

impl CheckpointRetirementProof {
    pub fn job_id(&self) -> Result<String, &'static str> {
        let value = serde_json::json!({"approval": self.approval, "receipt": self.receipt});
        let bytes = encode_canonical(&value).map_err(|_| "retirement proof canonical encoding")?;
        Ok(Digest32(tagged_hash("crypto.v3.CheckpointRetirementJob.v1", &bytes)).to_hex())
    }

    pub(crate) fn text_fields(&self) -> impl Iterator<Item = &str> {
        [
            &self.approval.checkpoint_root,
            &self.receipt.original.path,
            &self.receipt.physical.path,
            &self.receipt.basis.path,
        ]
        .into_iter()
        .map(String::as_str)
        .chain(self.prepared_source_set.iter().flatten().flat_map(|r| {
            [
                r.original.path.as_str(),
                r.physical.path.as_str(),
                r.basis.path.as_str(),
            ]
        }))
        .chain(self.cancellation_reason.as_deref())
    }

    pub fn source_path(&self) -> String {
        format!(
            "{}/{}",
            self.approval.checkpoint_root, self.receipt.original.path
        )
    }

    pub fn destination_path(&self) -> String {
        format!(
            "{}/{}",
            self.approval.checkpoint_root, self.receipt.physical.path
        )
    }

    pub(crate) fn validate_record(
        &self,
        record: &RetentionAppliedRecord,
    ) -> Result<(), &'static str> {
        let a = &self.approval;
        let r = &self.receipt;
        let cancelled = record.action == RetentionAction::CheckpointRetirementCancelled;
        match (&self.cancellation_reason, cancelled) {
            (Some(reason), true)
                if !reason.trim().is_empty()
                    && reason.len() <= MAX_CHECKPOINT_CANCELLATION_REASON_BYTES
                    && !reason.chars().any(char::is_control) => {}
            (None, false) => {}
            _ => return Err("checkpoint retirement cancellation reason differs"),
        }
        if a.checkpoint_root.is_empty()
            || a.checkpoint_root.ends_with('/')
            || a.checkpoint_root.chars().any(char::is_control)
            || a.ledger_seq == 0
            || a.ledger_seq > i64::MAX as u64
            || a.source_count == 0
            || a.source_count > MAX_CHECKPOINT_RETIREMENT_SOURCES
            || [a.plan_digest, a.run_key, a.source_set_digest].contains(&Digest32([0; 32]))
        {
            return Err("invalid checkpoint retirement approval pin");
        }
        if let Some(sources) = &self.prepared_source_set
            && (record.action != RetentionAction::CheckpointRetirementPrepared
                || sources.len() != a.source_count
                || sources.first() != Some(r)
                || checkpoint_retirement_source_digest(sources)? != a.source_set_digest)
        {
            return Err("durable approved source set differs from preparation");
        }
        let directory = r
            .original
            .path
            .rsplit_once('/')
            .ok_or("retirement owner missing")?
            .0;
        for pointer in [&r.original, &r.physical, &r.basis] {
            if pointer.bytes == 0
                || pointer.bytes > i64::MAX as u64
                || pointer.path.contains(['\\', ':'])
                || pointer.path.starts_with('/')
                || pointer.path.split('/').any(|p| {
                    p.is_empty() || p == "." || p == ".." || p.chars().any(char::is_control)
                })
                || pointer.path.rsplit_once('/').map(|v| v.0) != Some(directory)
            {
                return Err("invalid checkpoint retirement file identity");
            }
        }
        if r.original == r.basis
            || r.physical.path != format!("{}.packed", r.original.path)
            || [&r.original, &r.basis]
                .iter()
                .any(|p| p.path != format!("{directory}/{}.cpipc", p.sha256.to_hex()))
            || r.verified_at_ms < 0
            || r.verified_at_ms
                .checked_add(super::DEFAULT_SOURCE_REMOVAL_GRACE_MS)
                .is_none_or(|due| due > record.at_ms)
            || record.policy_id != CHECKPOINT_REPLACEMENT_POLICY
            || record.class != RetentionClass::DerivedRebuildable
            || record.source_role != SourceRole::Original
            || record.tier != "LOCAL"
            || record.job_id != self.job_id()?
            || record.src_paths != [self.source_path()]
            || record.src_bytes
                != if cancelled {
                    0
                } else {
                    r.original.bytes as i64
                }
            || record.logical_hash != r.original.sha256.to_hex()
            || record.dst_path != self.destination_path()
        {
            return Err("checkpoint retirement proof differs from recorded source or grace");
        }
        let before = if cancelled {
            0
        } else {
            record
                .src_bytes
                .checked_add(r.physical.bytes as i64)
                .ok_or("checkpoint retirement byte overflow")?
        };
        let after = match record.action {
            RetentionAction::CheckpointRetirementPrepared => before,
            RetentionAction::SourceRemoved => r.physical.bytes as i64,
            RetentionAction::CheckpointRetirementCancelled => 0,
            RetentionAction::Archived => {
                return Err("checkpoint intent is not a Parquet archive job");
            }
        };
        if record.bytes_before != before || record.bytes_after != after {
            return Err("checkpoint retirement byte accounting differs");
        }
        Ok(())
    }
}
