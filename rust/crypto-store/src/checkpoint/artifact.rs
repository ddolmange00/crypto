//! Write-once content-addressed files, authenticated before and after bounded decoding.
use std::cell::Cell;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::Digest32;
use serde::Serialize;
use serde::de::{DeserializeOwned, DeserializeSeed};

use super::encoding_observation::ObservedSink;
use super::framing::{FrameSink, FrameSource};
use super::{
    CheckpointEncodingObservation, CheckpointError, CheckpointLimits, Result, SNAPSHOT_TAG,
};
use crate::ledger::CheckpointFile;
use crate::retention::durable::sync_parent_dir;

static STAGING_SEQUENCE: AtomicU64 = AtomicU64::new(0);

fn invalid(reason: &str) -> CheckpointError {
    CheckpointError::Format(reason.into())
}

fn validate_relative(value: &str) -> Result<()> {
    if value.is_empty()
        || value.contains(['\\', ':'])
        || value.starts_with('/')
        || value
            .split('/')
            .any(|s| s.is_empty() || s == "." || s == ".." || s.chars().any(char::is_control))
    {
        return Err(invalid("artifact path is not a confined relative path"));
    }
    Ok(())
}

fn confined(root: &Path, relative: &str) -> Result<PathBuf> {
    validate_relative(relative)?;
    let root = root.canonicalize()?;
    let path = root.join(relative).canonicalize()?;
    if !path.starts_with(&root) || path == root {
        return Err(invalid("artifact path escapes root"));
    }
    Ok(path)
}

struct Staging(PathBuf);
impl Drop for Staging {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

struct HashWriter<'a> {
    file: &'a mut File,
    hash: TaggedHasher,
    bytes: u64,
    max: u64,
    exceeded: &'a Cell<bool>,
}
impl Write for HashWriter<'_> {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        if self
            .bytes
            .checked_add(bytes.len() as u64)
            .is_none_or(|n| n > self.max)
        {
            self.exceeded.set(true);
            return Err(std::io::Error::other("checkpoint file budget exceeded"));
        }
        let count = self.file.write(bytes)?;
        self.hash.update(&bytes[..count]);
        self.bytes += count as u64;
        Ok(count)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.file.flush()
    }
}

struct HashReader<'a> {
    file: &'a mut File,
    hash: TaggedHasher,
    bytes: u64,
    max: u64,
    exceeded: &'a Cell<bool>,
}
impl Read for HashReader<'_> {
    fn read(&mut self, bytes: &mut [u8]) -> std::io::Result<usize> {
        let count = self.file.read(bytes)?;
        if self
            .bytes
            .checked_add(count as u64)
            .is_none_or(|n| n > self.max)
        {
            self.exceeded.set(true);
            return Err(std::io::Error::other("checkpoint file budget exceeded"));
        }
        self.hash.update(&bytes[..count]);
        self.bytes += count as u64;
        Ok(count)
    }
}

fn authenticate(file: &mut File, pointer: &CheckpointFile, limits: CheckpointLimits) -> Result<()> {
    if pointer.bytes > limits.max_file_bytes {
        return Err(CheckpointError::Limit("file bytes"));
    }
    if file.metadata()?.len() != pointer.bytes {
        return Err(invalid("artifact digest or byte length differs"));
    }
    file.seek(SeekFrom::Start(0))?;
    let mut hash = TaggedHasher::new(SNAPSHOT_TAG);
    let mut bytes = 0u64;
    let mut buffer = [0u8; 65536];
    loop {
        let count = file.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        bytes = bytes
            .checked_add(count as u64)
            .ok_or(CheckpointError::Limit("file bytes"))?;
        if bytes > limits.max_file_bytes {
            return Err(CheckpointError::Limit("file bytes"));
        }
        hash.update(&buffer[..count]);
    }
    if bytes != pointer.bytes || Digest32(hash.finalize()) != pointer.sha256 {
        return Err(invalid("artifact digest or byte length differs"));
    }
    file.seek(SeekFrom::Start(0))?;
    Ok(())
}

/// Publish a complete fsynced artifact without replacing any existing content-addressed file.
pub fn write_checkpoint<T: Serialize>(
    root: &Path,
    relative_dir: &str,
    state: &T,
    limits: CheckpointLimits,
) -> Result<CheckpointFile> {
    write_checkpoint_inner(root, relative_dir, state, limits, None)
}

/// Observe the same single serializer pass. Metadata survives errors; it cannot change the
/// encoded bytes, caller budgets, publication result, or the unvisited tail's unknown size.
pub fn write_checkpoint_observed<T: Serialize>(
    root: &Path,
    relative_dir: &str,
    state: &T,
    limits: CheckpointLimits,
    observation: &mut CheckpointEncodingObservation,
) -> Result<CheckpointFile> {
    *observation = CheckpointEncodingObservation::default();
    let result = write_checkpoint_inner(root, relative_dir, state, limits, Some(&mut *observation));
    observation.artifact_published = result.is_ok();
    if let Err(error) = &result {
        observation.record_failure(error, "ARTIFACT");
    }
    result
}

fn write_checkpoint_inner<T: Serialize>(
    root: &Path,
    relative_dir: &str,
    state: &T,
    limits: CheckpointLimits,
    observation: Option<&mut CheckpointEncodingObservation>,
) -> Result<CheckpointFile> {
    limits.validate()?;
    validate_relative(relative_dir)?;
    fs::create_dir_all(root)?;
    let root = root.canonicalize()?;
    // Create one level at a time and verify symlink confinement before proceeding deeper.
    let mut directory = root.clone();
    for segment in relative_dir.split('/') {
        directory.push(segment);
        match fs::create_dir(&directory) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(e.into()),
        }
        directory = directory.canonicalize()?;
        if !directory.starts_with(&root) || !directory.is_dir() {
            return Err(invalid("artifact directory escapes root"));
        }
    }
    let id = STAGING_SEQUENCE.fetch_add(1, Ordering::Relaxed);
    let staging_path = directory.join(format!(".checkpoint-{}-{id}.partial", std::process::id()));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&staging_path)?;
    // Cleanup ownership begins only after our create_new succeeded.
    let staging = Staging(staging_path);
    let exceeded = Cell::new(false);
    let writer = HashWriter {
        file: &mut file,
        hash: TaggedHasher::new(SNAPSHOT_TAG),
        bytes: 0,
        max: limits.max_file_bytes,
        exceeded: &exceeded,
    };
    let result = (|| {
        let mut sink = FrameSink::new(writer, limits)?;
        if let Some(observation) = observation {
            let encoded = {
                let mut observed = ObservedSink {
                    sink: &mut sink,
                    observation: &mut *observation,
                };
                super::encode::write(state, &mut observed, limits)
            };
            observation.serialization_completed = encoded.is_ok();
            if let Err(error) = &encoded {
                observation.record_failure(error, "SERIALIZATION");
            }
            encoded?;
        } else {
            super::encode::write(state, &mut sink, limits)?;
        }
        sink.finish()
    })();
    let writer = match result {
        Ok(v) => v,
        Err(_) if exceeded.get() => return Err(CheckpointError::Limit("file bytes")),
        Err(e) => return Err(e),
    };
    let digest = Digest32(writer.hash.finalize());
    let bytes = writer.bytes;
    file.sync_all()?;
    drop(file);
    let name = format!("{}.cpipc", digest.to_hex());
    let destination = directory.join(&name);
    let pointer = CheckpointFile {
        sha256: digest,
        path: format!("{relative_dir}/{name}"),
        bytes,
    };
    // Hard-link publication is atomic and cannot overwrite an existing destination.
    match fs::hard_link(&staging.0, &destination) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
            let path = confined(&root, &pointer.path)?;
            let mut existing = File::open(path)?;
            authenticate(&mut existing, &pointer, limits)?;
        }
        Err(e) => return Err(e.into()),
    }
    sync_parent_dir(&destination).map_err(|e| invalid(&e.to_string()))?;
    Ok(pointer)
}

/// Authenticate all bytes before Arrow/serde, then authenticate again through the same handle.
pub fn read_checkpoint<T: DeserializeOwned>(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<T> {
    read_checkpoint_with_seed(
        root,
        pointer,
        limits,
        super::decode::TypedSeed::<T>(std::marker::PhantomData),
    )
}

/// Caller-owned typed allocation checks use the same authenticated physical decoder.
/// A seed cannot alter file/frame/token/text/depth fences or the returned byte authentication.
pub fn read_checkpoint_with_seed<S, T>(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
    seed: S,
) -> Result<T>
where
    S: for<'de> DeserializeSeed<'de, Value = T>,
{
    limits.validate()?;
    if pointer.bytes > limits.max_file_bytes {
        return Err(CheckpointError::Limit("file bytes"));
    }
    validate_relative(&pointer.path)?;
    if Path::new(&pointer.path)
        .file_name()
        .and_then(|s| s.to_str())
        != Some(&format!("{}.cpipc", pointer.sha256.to_hex()))
    {
        return Err(invalid("artifact filename differs from digest"));
    }
    let path = confined(root, &pointer.path)?;
    let mut file = File::open(path)?;
    authenticate(&mut file, pointer, limits)?;
    let exceeded = Cell::new(false);
    let input = HashReader {
        file: &mut file,
        hash: TaggedHasher::new(SNAPSHOT_TAG),
        bytes: 0,
        max: limits.max_file_bytes,
        exceeded: &exceeded,
    };
    let result = (|| {
        let mut source = FrameSource::new(input, limits)?;
        let value = super::decode::read_with_seed(&mut source, limits, seed)?;
        let input = source.finish()?;
        if input.bytes != pointer.bytes || Digest32(input.hash.finalize()) != pointer.sha256 {
            return Err(invalid("artifact changed while decoding"));
        }
        Ok(value)
    })();
    if exceeded.get() {
        return Err(CheckpointError::Limit("file bytes"));
    }
    result
}
