//! Physical prefix identity shared by the writer and positioned replay, one row at a time.
use crypto_domain::canonical::{TaggedHasher, encode_canonical, tagged_hash};
use crypto_domain::ids::Digest32;
use serde::{Deserialize, Serialize};

use super::{TapeError, TapeRecord};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TapePrefix {
    pub first_seq: u64,
    pub digest: Digest32,
}

impl TapePrefix {
    pub fn new(first_seq: u64) -> Result<Self, TapeError> {
        if first_seq == 0 {
            return Err(TapeError::Policy("physical prefix starts at zero".into()));
        }
        Ok(Self {
            first_seq,
            digest: Digest32(tagged_hash(
                "crypto.v3.DecisionTapePrefixStart.v1",
                &first_seq.to_le_bytes(),
            )),
        })
    }

    /// Append an already bounded canonical physical row (physical_row_bytes).
    pub fn append_canonical(&mut self, bytes: &[u8]) {
        let row = tagged_hash("crypto.v3.DecisionTapePhysicalRow.v1", bytes);
        let mut hasher = TaggedHasher::new("crypto.v3.DecisionTapePrefixChain.v1");
        hasher.update(&self.digest.0);
        hasher.update(&row);
        self.digest = Digest32(hasher.finalize());
    }
}

/// Caller must validate its record size before this allocation. Native writer/reader and
/// decision decoder apply their existing record bound; this never serializes a full prefix.
pub fn physical_row_bytes(seq: u64, record: &TapeRecord) -> Result<Vec<u8>, TapeError> {
    #[derive(Serialize)]
    struct Row<'a> {
        seq: u64,
        key: &'a crypto_domain::envelope::TapeOrderKey,
        envelope: &'a crypto_domain::envelope::EventEnvelope,
        payload: &'a serde_json::Value,
    }
    let row = Row {
        seq,
        key: &record.key,
        envelope: &record.envelope,
        payload: &record.payload,
    };
    let invalid = |e: String| TapeError::InvalidRecord { reason: e };
    let value = serde_json::to_value(row).map_err(|e| invalid(e.to_string()))?;
    encode_canonical(&value).map_err(|e| invalid(e.to_string()))
}
