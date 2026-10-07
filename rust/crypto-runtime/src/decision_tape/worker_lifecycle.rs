//! Original receive-worker failure evidence. This is metadata, never a Kernel input or authority.
use super::*;
use crypto_domain::ids::Digest32;

pub const WORKER_FAULT_VERSION: &str = "crypto.v3.WorkerFault.v1";
// Fixed owner/cause/time/digests only; share the existing bounded R11 metadata envelope.
pub const WORKER_FAULT_MAX_BYTES: usize = MINUTE_ADMISSION_MAX_BYTES;

/// Wire identities of the existing receive tasks, independent of the optional live IO module.
/// The live bridge checks a one-to-one mapping; these keys create no task or cursor owner.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum WorkerFaultOwner {
    WsPublic,
    WsMarket,
    RestKlines1m,
    RestPremiumIndex,
    RestMarkPriceKlines1m,
    RestAggTrades,
    RestOpenInterest,
    RestOpenInterestHist5m,
    RestGlobalLongShortAccountRatio5m,
    RestTopLongShortPositionRatio5m,
    RestFundingRate,
    Depth,
    Hyperliquid,
}

/// Actual unexpected join completion; ordinary HTTP/WS request failures are separate inputs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum WorkerTermination {
    Panicked,
    UnexpectedReturn,
    UnexpectedCanceled,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WorkerFaultRecord {
    pub version: String,
    pub worker: WorkerFaultOwner,
    pub cause: WorkerTermination,
    pub observed_at: Ts,
    pub ingest_seq: u64,
    pub census_policy_digest: Digest32,
    pub recorder_policy_digest: Digest32,
}

impl WorkerFaultRecord {
    pub fn validate(&self) -> Result<(), DecisionTapeError> {
        if self.version != WORKER_FAULT_VERSION
            || self.observed_at.0 < 0
            || self.ingest_seq == u64::MAX
            || self.census_policy_digest == Digest32([0; 32])
            || self.recorder_policy_digest == Digest32([0; 32])
        {
            return Err(invalid(
                "worker fault schema, original clock, sequence or policy differs",
            ));
        }
        Ok(())
    }
}

pub fn encode_worker_fault(fault: &WorkerFaultRecord) -> Result<TapeRecord, DecisionTapeError> {
    bounds::preflight(fault, WORKER_FAULT_MAX_BYTES)?;
    fault.validate()?;
    let mut record = build_typed_record(fault, fault.observed_at, WORKER_FAULT_VERSION)?;
    record.envelope.ingest_seq = Some(fault.ingest_seq);
    record.key = TapeOrderKey::new(
        fault.observed_at,
        EventClass::ClockTick,
        None,
        None,
        Some(Venue::BinanceUm),
        None,
        Some(fault.ingest_seq),
    );
    bounds::record_bytes(&record, WORKER_FAULT_MAX_BYTES)?;
    Ok(record)
}

/// Canonical original outer/token/digest only. The recorder reader additionally checks the
/// durable reservation; cold consumers bind original physical seq1/prefix and Core policy.
pub fn decode_worker_fault(
    record: &TapeRecord,
) -> Result<Option<WorkerFaultRecord>, DecisionTapeError> {
    let version = record
        .payload
        .get("version")
        .and_then(serde_json::Value::as_str);
    if version != Some(WORKER_FAULT_VERSION) {
        if version.is_some_and(|value| value.starts_with("crypto.v3.WorkerFault.")) {
            return Err(invalid("unsupported worker fault version"));
        }
        return Ok(None);
    }
    bounds::record_bytes(record, WORKER_FAULT_MAX_BYTES)?;
    let fault = WorkerFaultRecord::deserialize(&record.payload).map_err(invalid)?;
    if encode_worker_fault(&fault)? != *record {
        return Err(invalid(
            "worker fault canonical payload, envelope, key or digest differs",
        ));
    }
    Ok(Some(fault))
}
