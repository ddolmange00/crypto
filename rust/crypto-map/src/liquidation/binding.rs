//! Immutable history binding with bounded canonical temporaries. This v2 encoding hashes one
//! fixed-size identity digest, then each section's labeled length digest and its ordered labeled
//! chunk digests. Fixed 32-byte digests prevent concatenation ambiguity; labels and chunk indices
//! prevent section/order ambiguity. The chunk size is an encoding constant, not a trading knob.
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use serde::Serialize;

use super::{LiqInputs, LiqMapError, LiqMapPolicy};

const INPUT_BINDING_CHUNK_ROWS: usize = 1024;

fn digest<T: Serialize>(tag: &str, value: &T) -> Result<Digest32, LiqMapError> {
    canonical_digest(tag, value).map_err(|_| LiqMapError::Order {
        detail: "cannot bind immutable liquidation inputs",
    })
}

pub(super) fn calculate_input_binding(
    symbol: Symbol,
    policy: &LiqMapPolicy,
    inputs: &LiqInputs,
    data_start: Ts,
) -> Result<Digest32, LiqMapError> {
    let mut hasher = TaggedHasher::new("crypto.v3.LiqRunnerInputs.chunked.v2");
    hasher.update(
        &digest(
            "crypto.v3.LiqRunnerInputs.identity.v2",
            &(symbol, policy, data_start, INPUT_BINDING_CHUNK_ROWS),
        )?
        .0,
    );
    append_section(&mut hasher, "minutes", &inputs.minutes)?;
    append_section(&mut hasher, "oi", &inputs.oi)?;
    append_section(&mut hasher, "top", &inputs.top)?;
    append_section(&mut hasher, "hyperliquid", &inputs.hyperliquid)?;
    Ok(Digest32(hasher.finalize()))
}

fn append_section<T: Serialize>(
    hasher: &mut TaggedHasher,
    label: &str,
    rows: &[T],
) -> Result<(), LiqMapError> {
    hasher.update(&digest("crypto.v3.LiqRunnerInputs.section.v2", &(label, rows.len()))?.0);
    for (index, chunk) in rows.chunks(INPUT_BINDING_CHUNK_ROWS).enumerate() {
        hasher.update(&digest("crypto.v3.LiqRunnerInputs.chunk.v2", &(label, index, chunk))?.0);
    }
    Ok(())
}
