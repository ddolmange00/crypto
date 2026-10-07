//! Actual resident resource observations through the existing projection publisher.
//! All sources below must be borrowed from already observed native owners.
use crypto_domain::num::Ts;
use crypto_domain::readmodel::AxisProjection;
use crypto_store::ledger::{LedgerHealth, WalCheckpoint, Watermark};
use crypto_store::readmodel::ReadModelError;
use serde_json::json;

pub(crate) use crate::maintain::StorageObservation;

/// Getter mirrors the existing LedgerWalMaintenance owner without probing or checkpointing.
pub(crate) struct LedgerWalObservation<'a> {
    pub observed_at: Option<Ts>,
    pub health: Option<LedgerHealth>,
    pub supported: Option<bool>,
    pub ready: bool,
    pub outcome: &'a str,
    pub attempts: u64,
    pub busy_attempts: u64,
    pub failed_attempts: u64,
    pub last_attempt: Option<Ts>,
    pub last_success: Option<Ts>,
    pub failure_since: Option<Ts>,
    pub checkpoint: Option<WalCheckpoint>,
    pub probe_error: Option<&'a str>,
    pub checkpoint_error: Option<&'a str>,
    pub writer_error: Option<&'a str>,
}

pub(crate) struct ResidentHealthObservation<'a> {
    pub observed_at: Ts,
    pub watermark: Watermark,
    pub watermark_channel_open: bool,
    pub storage: Option<&'a StorageObservation>,
    pub wal: LedgerWalObservation<'a>,
    pub control_observed_at: Option<Ts>,
    pub control_reason: Option<&'a str>,
    pub applied_inbox_seq: Option<i64>,
    pub operator_receipts: &'a super::operator::OperatorReceiptCache,
    pub activation_receipts: Option<&'a super::activation::ActivationReceiptCache>,
    pub checkpoint_at: Option<Ts>,
    pub checkpoint_writes: u64,
    #[cfg(feature = "live")]
    pub worker_health: Option<&'a crate::live::recorder::core::WorkerHealthBook>,
}

/// Keep the original decision as_of/ledger_ref/fingerprint. Row clocks are separate observations.
/// Writer W1+ refusal remains authoritative; this mapper never creates publication authority.
pub(crate) fn overlay(
    health: &mut AxisProjection,
    observation: &ResidentHealthObservation<'_>,
    previous_projection_error: Option<&str>,
    last_published_cut: Option<Ts>,
) -> Result<(), ReadModelError> {
    if health.axis != "health" || observation.observed_at.0 < health.as_of_us {
        return Err(ReadModelError(
            "health observation precedes its confirmed cut".into(),
        ));
    }
    let at = observation.observed_at;
    if observation.storage.is_some_and(|value| {
        value.sample.at > at
            || value.zone_as_of.is_some_and(|time| time > at)
            || value.free_observed_at.is_some_and(|time| time > at)
            || value.zone_every_us <= 0
            || value.free_every_us <= 0
    }) || observation.wal.observed_at.is_some_and(|time| time > at)
        || observation
            .control_observed_at
            .is_some_and(|time| time > at)
        || observation.checkpoint_at.is_some_and(|time| time > at)
    {
        return Err(ReadModelError(
            "resident resource observation clock or cadence is invalid".into(),
        ));
    }
    #[cfg(feature = "live")]
    if observation
        .worker_health
        .is_some_and(|book| book.validate(at).is_err())
    {
        return Err(ReadModelError(
            "resident resource observation clock or cadence is invalid".into(),
        ));
    }
    health.rows.retain(|row| {
        !row.get("key")
            .and_then(serde_json::Value::as_str)
            .is_some_and(|key| key.starts_with("observed:"))
    });
    let mut rows = Vec::with_capacity(5);
    let storage = observation.storage;
    let storage_stale = storage.is_some_and(|value| {
        value
            .zone_as_of
            .is_some_and(|at| observation.observed_at.0.saturating_sub(at.0) > value.zone_every_us)
            || value.free_observed_at.is_some_and(|at| {
                observation.observed_at.0.saturating_sub(at.0) > value.free_every_us
            })
    });
    rows.push(json!({
        "key":"observed:storage", "kind":"STORAGE", "observed_at_us":storage.map(|v|v.sample.at.0),
        "zone_as_of_us":storage.and_then(|v|v.zone_as_of).map(|v|v.0),
        "free_observed_at_us":storage.and_then(|v|v.free_observed_at).map(|v|v.0),
        "zone_every_us":storage.map(|v|v.zone_every_us), "free_every_us":storage.map(|v|v.free_every_us),
        "used_bytes":storage.filter(|v|v.zone_as_of.is_some()).map(|v|v.sample.budget_used.to_string()),
        "cap_bytes":storage.filter(|v|v.zone_as_of.is_some()).map(|v|v.sample.budget_total.to_string()),
        "free_bytes":storage.and_then(|v|v.sample.free_bytes).map(|v|v.to_string()),
        "watermark":format!("{:?}",observation.watermark),
        "state":if !observation.watermark_channel_open {"DEGRADED"} else if storage.is_none() {"UNOBSERVED"}
            else if observation.watermark != Watermark::W0 {"DEGRADED"} else if storage_stale {"STALE"} else {"OBSERVED"},
        "reason":if !observation.watermark_channel_open {Some("WATERMARK_CHANNEL_CLOSED".into())}
            else if storage_stale {Some("STORAGE_OBSERVATION_EXCEEDS_NATIVE_POLICY_CADENCE".into())}
            else {storage.map(|v|v.sample.reasons.join(";")).or_else(||Some("STORAGE_OBSERVATION_UNAVAILABLE".into()))},
    }));
    let wal = &observation.wal;
    rows.push(json!({
        "key":"observed:ledger-wal", "kind":"LEDGER_WAL", "observed_at_us":wal.observed_at.map(|v|v.0),
        "state":if wal.observed_at.is_none() {"UNOBSERVED"} else if wal.supported==Some(false) {"UNSUPPORTED"}
            else if wal.ready {"READY"} else {"DEGRADED"}, "value":wal.outcome,
        "db_bytes":wal.health.map(|v|v.db_bytes.to_string()), "wal_bytes":wal.health.map(|v|v.wal_bytes.to_string()),
        "wal_alarm":wal.health.map(|v|v.wal_alarm), "wal_degraded":wal.health.map(|v|v.wal_degraded),
        "attempts":wal.attempts.to_string(), "busy_attempts":wal.busy_attempts.to_string(), "failed_attempts":wal.failed_attempts.to_string(),
        "last_attempt_us":wal.last_attempt.map(|v|v.0), "last_success_us":wal.last_success.map(|v|v.0),
        "failure_since_us":wal.failure_since.map(|v|v.0),
        "wal_busy":wal.checkpoint.map(|v|v.busy),
        "wal_frames":wal.checkpoint.map(|v|v.wal_frames.to_string()),
        "checkpointed_frames":wal.checkpoint.map(|v|v.checkpointed_frames.to_string()),
        "reason":wal.writer_error.or(wal.probe_error).or(wal.checkpoint_error),
    }));
    rows.push(json!({
        "key":"observed:control", "kind":"CONTROL_INBOX", "observed_at_us":observation.control_observed_at.map(|v|v.0),
        "state":if observation.control_observed_at.is_none() {"UNOBSERVED"}
            else if observation.control_reason.is_some() {"UNREADABLE"} else {"READABLE"},
        "applied_inbox_seq":observation.applied_inbox_seq.map(|seq|seq.to_string()),
        "reason":observation.control_reason,
    }));
    rows.push(json!({
        "key":"observed:checkpoint", "kind":"CHECKPOINT", "observed_at_us":observation.checkpoint_at.map(|v|v.0),
        "state":if observation.checkpoint_at.is_some() {"WRITTEN"} else {"UNOBSERVED"},
        "writes":observation.checkpoint_writes.to_string(),
    }));
    rows.push(json!({
        "key":"observed:projection", "kind":"PROJECTION", "observed_at_us":observation.observed_at.0,
        "state":if previous_projection_error.is_some() {"LAST_ATTEMPT_ERROR"}
            else if last_published_cut.is_none() {"UNPUBLISHED"} else {"LAST_ATTEMPT_SUCCEEDED"},
        "last_published_cut_us":last_published_cut.map(|v|v.0), "reason":previous_projection_error,
    }));
    #[cfg(feature = "live")]
    if let Some(book) = observation.worker_health {
        rows.reserve(book.rows.len());
        for worker in &book.rows {
            rows.push(json!({
                "key":format!("observed:worker:{:?}",worker.worker), "kind":"TRANSPORT_WORKER",
                "state":format!("{:?}",worker.state), "value":format!("{:?}",worker.worker),
                "observed_at_us":worker.observed_at.0,
                "failure_since_us":worker.terminated_at.map(|at|at.0),
                "reason":worker.termination.map(|cause|format!("{cause:?}")),
                "source_received_at_us":worker.source.as_ref().map(|source|source.received_at.0),
            }));
        }
    } else {
        rows.push(
            json!({"key":"observed:workers", "kind":"TRANSPORT_WORKER", "state":"UNARMED",
            "reason":"WORKER_SUPERVISION_NOT_OBSERVED"}),
        );
    }
    for row in rows {
        let serde_json::Value::Object(row) = row else {
            return Err(ReadModelError("health row is not an object".into()));
        };
        health.rows.push(row);
    }
    health.rows.extend(
        observation
            .operator_receipts
            .read_rows(observation.applied_inbox_seq, observation.observed_at),
    );
    if let Some(receipts) = observation.activation_receipts {
        health
            .rows
            .extend(receipts.read_rows(observation.observed_at));
    }
    // Existing readmodel budget and exact typed-column contract, not a new resource threshold.
    health.validate(50_000, 8 << 20).map_err(ReadModelError)
}
