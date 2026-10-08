//! Read-only storage measurement on explicitly named immutable files; no ledger/runtime access.
use std::error::Error;
use std::path::Path;
use std::time::Instant;

use crypto_domain::ids::Digest32;
use crypto_store::checkpoint::{CheckpointBasis, CheckpointLimits};
use crypto_store::ledger::CheckpointFile;

fn pointer(root: &Path, relative: &str) -> Result<CheckpointFile, Box<dyn Error>> {
    let digest = Path::new(relative)
        .file_stem()
        .and_then(|name| name.to_str())
        .ok_or("digest filename")?;
    Ok(CheckpointFile {
        sha256: Digest32::from_hex(digest)?,
        path: relative.into(),
        bytes: root.join(relative).metadata()?.len(),
    })
}

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<_> = std::env::args().collect();
    if args.len() != 4 {
        return Err("usage: checkpoint_reuse_measure ROOT BASIS_RELATIVE SOURCE_RELATIVE".into());
    }
    let root = Path::new(&args[1]);
    let limits = CheckpointLimits {
        max_file_bytes: 768 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 128_000_000,
        max_text_bytes: 256 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    };
    let began = Instant::now();
    let basis = CheckpointBasis::prepare(root, &pointer(root, &args[2])?, limits, 16 << 20)?;
    let index_ms = began.elapsed().as_millis();
    let began = Instant::now();
    let report = basis.measure_reuse(root, &pointer(root, &args[3])?, limits)?;
    println!(
        "{}",
        serde_json::json!({"index_ms": index_ms, "measure_ms": began.elapsed().as_millis(),
        "measurement": report, "claim": "physical codec only; no typed recovery or publication"})
    );
    Ok(())
}
