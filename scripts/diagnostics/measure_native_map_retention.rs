//! Read-only checkpoint measurement using the existing native decoder and map reducer.
//! Build with cargo build --manifest-path rust/Cargo.toml --locked --offline
//! -p crypto-runtime --example measure_native_map_retention (the shared workspace target).
//! Usage: measure_native_map_retention <repo> <resident.toml> <checkpoint-seq> [owners|interrupt].
//! Prints JSONL only; does not start a kernel, publish a checkpoint or mutate an original.
//! One map owner is decoded/expanded at a time. Other sections are authenticated but skipped;
//! this is a component measurement, not full native recovery or an RSS plateau claim.
use std::{fmt, io::Write, path::PathBuf, sync::OnceLock, time::Instant};

use crypto_domain::{
    canonical::TaggedHasher,
    num::{Px, Ts},
    snapshot::SnapshotLimits,
    symbol::Symbol,
};
use crypto_map::{
    policy::MapPolicy,
    producers::{MapStream, MapStreamSnapshot, PitFacts, StreamLimits},
};
use crypto_runtime::kernel::ledger::snapshot::VerifiedLedgerCheckpoint;
use crypto_store::{
    checkpoint::{
        CheckpointLimits, CheckpointReadControl, read_checkpoint, read_checkpoint_controlled,
    },
    ledger::{LedgerPolicy, LedgerReader},
};
use serde::{
    Deserialize,
    de::{Error as _, IgnoredAny, SeqAccess, Visitor},
};
#[path = "measure_native_map_retention/census.rs"]
mod census;
#[path = "measure_native_map_retention/owners.rs"]
mod owners;

#[derive(Deserialize)]
struct Config {
    tick_e8: i64,
    ledger_path: PathBuf,
    checkpoint_root: PathBuf,
    max_checkpoint_file_bytes: u64,
    max_checkpoint_tokens: u64,
    max_snapshot_entries: usize,
    max_snapshot_text_bytes: usize,
}
impl Config {
    fn owner(&self) -> SnapshotLimits {
        SnapshotLimits {
            max_entries: self.max_snapshot_entries,
            max_string_bytes: self.max_snapshot_text_bytes,
        }
    }
    fn artifact(&self) -> CheckpointLimits {
        // The resident preparation::checkpoint_limits framing policy, unchanged.
        CheckpointLimits {
            max_file_bytes: self.max_checkpoint_file_bytes,
            max_frame_bytes: self.max_checkpoint_file_bytes.min(4 << 20),
            max_frame_uncompressed_bytes: 4 << 20,
            max_tokens: self.max_checkpoint_tokens,
            max_text_bytes: self.max_snapshot_text_bytes as u64,
            max_scalar_bytes: 65536,
            max_depth: 128,
            frame_rows: 4096,
            frame_text_bytes: 65536,
        }
    }
}
static SETTINGS: OnceLock<Config> = OnceLock::new();
fn config() -> Result<&'static Config, &'static str> {
    SETTINGS
        .get()
        .ok_or("diagnostic config must precede decode")
}

struct Count {
    bytes: u64,
    hash: TaggedHasher,
}
impl Count {
    fn new() -> Self {
        Self {
            bytes: 0,
            hash: TaggedHasher::new("crypto.diagnostic.map-retention.v1"),
        }
    }
    fn finish(self) -> (u64, crypto_domain::ids::Digest32) {
        (
            self.bytes,
            crypto_domain::ids::Digest32(self.hash.finalize()),
        )
    }
}
impl Write for Count {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.bytes += bytes.len() as u64;
        self.hash.update(bytes);
        Ok(bytes.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}
fn json_measure(
    value: &impl serde::Serialize,
) -> Result<(u64, crypto_domain::ids::Digest32), serde_json::Error> {
    let mut counter = Count::new();
    serde_json::to_writer(&mut counter, value)?;
    Ok(counter.finish())
}
fn current_digest(facts: &PitFacts) -> std::io::Result<crypto_domain::ids::Digest32> {
    let mut counter = Count::new();
    write!(
        counter,
        "{:?}/{:?}/{:?}/{:?}",
        facts.symbol(),
        facts.decision_at(),
        facts.unscaled(),
        facts.members()
    )?;
    for lineage in facts.zones() {
        write!(
            counter,
            "{:?}/{:?}/{:?}",
            lineage.level_id(),
            lineage.producer(),
            lineage.revision_at(facts.decision_at())
        )?;
    }
    Ok(counter.finish().1)
}

struct Stream(MapStreamSnapshot);
impl<'de> Deserialize<'de> for Stream {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        MapStreamSnapshot::deserialize_artifact_with_limits(
            d,
            config().map_err(D::Error::custom)?.owner(),
        )
        .map(Self)
    }
}

// Exact artifact slots from history/snapshot/artifact.rs; bulky bar book/pending are skipped.
#[derive(Deserialize)]
struct OwnedWire(
    IgnoredAny,
    String,
    Ts,
    Symbol,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    Stream,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    StreamLimits,
    IgnoredAny,
);
fn measure(w: OwnedWire) -> Result<(), Box<dyn std::error::Error>> {
    let OwnedWire(_, schema, at, symbol, _, _, _, Stream(snapshot), _, _, _, _, limits, _) = w;
    if schema != "crypto.v3.OwnedHistorySnapshot.v2" {
        return Err("unsupported owned history".into());
    }
    let (before_json, _) = json_measure(&snapshot)?;
    let policy = MapPolicy::v3_initial();
    let started = Instant::now();
    let mut stream = MapStream::restore_snapshot_checked(
        snapshot,
        symbol,
        Px(config()?.tick_e8),
        &policy,
        limits,
        at,
        config()?.owner(),
    )?;
    let restore_ms = started.elapsed().as_millis();
    let before = stream.measure_book();
    let current_before = current_digest(&stream.read_restored_facts()?.ok_or("missing cut")?)?;
    let began = Instant::now();
    stream.retain_current_revisions()?;
    let compact_ms = began.elapsed().as_millis();
    let after = stream.measure_book();
    let current_after = current_digest(
        &stream
            .read_restored_facts()?
            .ok_or("missing retained cut")?,
    )?;
    if current_before != current_after {
        return Err("current facts changed".into());
    }
    let retained = stream.capture_snapshot_checked(at)?;
    let (after_json, retained_digest) = json_measure(&retained)?;
    drop(stream);
    let restored = MapStream::restore_snapshot_checked(
        retained,
        symbol,
        Px(config()?.tick_e8),
        &policy,
        limits,
        at,
        config()?.owner(),
    )?;
    if json_measure(&restored.capture_snapshot_checked(at)?)?.1 != retained_digest {
        return Err("retained restore changed owner".into());
    }
    let census = census::measure(&restored)?;
    println!(
        "{}",
        serde_json::json!({
            "symbol": format!("{symbol:?}"), "captured_at_us": at.0,
            "bars": restored.retained_bars(), "zones": before.zones, "live_members": before.live_members,
            "live_zones": after.live_zones, "dissolved_zones": after.zones - after.live_zones,
            "retained_owner_census": census,
            "revisions_before": before.revisions, "revisions_after": after.revisions,
            "stream_json_bytes_before": before_json, "stream_json_bytes_after": after_json,
            "current_facts_digest": current_after.to_hex(), "retained_restore_identical": true,
            "restore_ms": restore_ms, "compact_ms": compact_ms,
        })
    );
    Ok(())
}

struct Row;
impl<'de> Deserialize<'de> for Row {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct RowVisitor;
        impl<'de> Visitor<'de> for RowVisitor {
            type Value = Row;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("owned native history pair")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut a: A) -> Result<Row, A::Error> {
                if a.next_element::<u8>()? != Some(0) {
                    return Err(A::Error::custom("not owned history"));
                }
                let wire = a
                    .next_element::<OwnedWire>()?
                    .ok_or_else(|| A::Error::custom("missing owned history"))?;
                if a.next_element::<IgnoredAny>()?.is_some() {
                    return Err(A::Error::custom("extra history slot"));
                }
                measure(wire).map_err(A::Error::custom)?;
                Ok(Row)
            }
        }
        d.deserialize_tuple(2, RowVisitor)
    }
}
struct Rows(usize);
impl<'de> Deserialize<'de> for Rows {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        struct RowsVisitor;
        impl<'de> Visitor<'de> for RowsVisitor {
            type Value = Rows;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("native history owners")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut a: A) -> Result<Rows, A::Error> {
                let mut count = 0;
                while a.next_element::<Row>()?.is_some() {
                    count += 1;
                    if count > crypto_domain::symbol::CORE_SYMBOLS.len() {
                        return Err(A::Error::custom("too many history owners"));
                    }
                }
                Ok(Rows(count))
            }
        }
        d.deserialize_seq(RowsVisitor)
    }
}
#[derive(Deserialize)]
struct Sections(
    String,
    String,
    crypto_domain::fingerprint::RunKey,
    Ts,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    Rows,
);
#[derive(Deserialize)]
struct File {
    schema: String,
    sections: Sections,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args = std::env::args().skip(1).collect::<Vec<_>>();
    if args.len() != 3 && !(args.len() == 4 && matches!(args[3].as_str(), "owners" | "interrupt")) {
        return Err("usage: <repo> <resident.toml> <checkpoint-seq> [owners|interrupt]".into());
    }
    let root = PathBuf::from(&args[0]).canonicalize()?;
    let settings: Config = toml::from_str(&std::fs::read_to_string(root.join(&args[1]))?)?;
    SETTINGS.set(settings).map_err(|_| "config already set")?;
    let ledger_path = root.join(&config()?.ledger_path);
    // Hold the existing writer lease in shared mode: native writers and checkpoint retirement
    // cannot change the measured original while this read-only component census is running.
    let lease = std::fs::File::open(crypto_store::ledger::lock_path_of(&ledger_path))?;
    lease.try_lock_shared()?;
    let ledger = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?;
    let anchor = VerifiedLedgerCheckpoint::read(&ledger, args[2].parse()?, ledger.meta().genesis)?;
    if args.get(3).is_some_and(|mode| mode == "interrupt") {
        return measure_interrupt(&root, &ledger, &anchor);
    }
    if args.len() == 4 {
        return owners::measure(&root, &ledger, &anchor);
    }
    let started = Instant::now();
    let file: File = read_checkpoint(
        &root.join(&config()?.checkpoint_root),
        anchor.file(),
        config()?.artifact(),
    )?;
    if file.schema != "crypto.v3.KernelStateCompanionFile.v2"
        || file.sections.0 != "crypto.v3.KernelStateSections.v1"
        || file.sections.2 != ledger.meta().genesis
        || file.sections.10.0 != crypto_domain::symbol::CORE_SYMBOLS.len()
    {
        return Err("unexpected original file identity or owner count".into());
    }
    println!(
        "{}",
        serde_json::json!({"verified_component_measurement": true, "checkpoint_seq": anchor.physical_seq(),
        "checkpoint_sha256": anchor.file().sha256.to_hex(), "decision_hash": anchor.chain().head().to_hex(),
        "engine": file.sections.1, "kernel_cut_us": file.sections.3.0, "owners": file.sections.10.0,
        "seconds": started.elapsed().as_secs_f64(), "operational_writes": 0})
    );
    Ok(())
}

fn measure_interrupt(
    root: &std::path::Path,
    ledger: &LedgerReader,
    anchor: &VerifiedLedgerCheckpoint,
) -> Result<(), Box<dyn std::error::Error>> {
    let original_tail = ledger.verify()?;
    let started = Instant::now();
    // Measurement-only deadline; production retains the existing STOP_FILE_POLL policy.
    let deadline = std::time::Duration::from_secs(5);
    let control = CheckpointReadControl::new(move || {
        if started.elapsed() >= deadline {
            Err(std::io::Error::other("diagnostic checkpoint read stop"))
        } else {
            Ok(())
        }
    });
    let error = read_checkpoint_controlled::<IgnoredAny>(
        &root.join(&config()?.checkpoint_root),
        anchor.file(),
        config()?.artifact(),
        &control,
    )
    .err()
    .ok_or("read finished before stop deadline; cancellation was not exercised")?;
    let elapsed = started.elapsed();
    if !error
        .to_string()
        .contains("diagnostic checkpoint read stop")
    {
        return Err(error.into());
    }
    if ledger.verify()? != original_tail {
        return Err("original ledger changed during read-only cancellation measurement".into());
    }
    println!(
        "{}",
        serde_json::json!({
            "measurement": "checkpoint_read_interrupt", "checkpoint_seq": anchor.physical_seq(),
            "checkpoint_sha256": anchor.file().sha256.to_hex(), "decision_hash": anchor.chain().head().to_hex(),
            "requested_after_ms": deadline.as_millis(), "elapsed_ms": elapsed.as_millis(),
            "response_after_deadline_ms": elapsed.saturating_sub(deadline).as_millis(),
            "outcome": "CANCELLED_BEFORE_RETURN", "fully_decoded_state": false, "operational_writes": 0,
        })
    );
    Ok(())
}
