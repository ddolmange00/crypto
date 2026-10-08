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

use super::CheckpointReadControl;
use super::encoding_observation::ObservedSink;
use super::packed::ArtifactFile;
use super::reuse::{CheckpointBasis, Sink, Source};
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

pub(super) fn confined(root: &Path, relative: &str) -> Result<PathBuf> {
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

pub(super) struct HashReader<'a> {
    file: &'a mut dyn Read,
    hash: TaggedHasher,
    bytes: u64,
    max: u64,
    exceeded: &'a Cell<bool>,
}
impl<'a> HashReader<'a> {
    pub(super) fn new(
        file: &'a mut dyn Read,
        limits: CheckpointLimits,
        exceeded: &'a Cell<bool>,
    ) -> Self {
        Self {
            file,
            hash: TaggedHasher::new(SNAPSHOT_TAG),
            bytes: 0,
            max: limits.max_file_bytes,
            exceeded,
        }
    }
    pub(super) fn verify(self, pointer: &CheckpointFile) -> Result<()> {
        if self.exceeded.get() {
            return Err(CheckpointError::Limit("file bytes"));
        }
        if self.bytes != pointer.bytes || Digest32(self.hash.finalize()) != pointer.sha256 {
            return Err(invalid("artifact changed while decoding"));
        }
        Ok(())
    }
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

pub(super) fn authenticate(
    file: &mut (impl Read + Seek),
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<()> {
    if pointer.bytes > limits.max_file_bytes {
        return Err(CheckpointError::Limit("file bytes"));
    }
    if file.seek(SeekFrom::End(0))? != pointer.bytes {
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
    write_checkpoint_inner(root, relative_dir, state, limits, None, None)
}

/// Publish exact state with spans referring only to a caller-pinned, authenticated standalone basis.
/// The basis remains a required immutable dependency; it cannot be retired while this file is kept.
pub fn write_checkpoint_with_basis<T: Serialize>(
    root: &Path,
    relative_dir: &str,
    state: &T,
    limits: CheckpointLimits,
    basis: &CheckpointBasis,
) -> Result<CheckpointFile> {
    write_checkpoint_inner(root, relative_dir, state, limits, None, Some(basis))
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
    let result = write_checkpoint_inner(
        root,
        relative_dir,
        state,
        limits,
        Some(&mut *observation),
        None,
    );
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
    basis: Option<&CheckpointBasis>,
) -> Result<CheckpointFile> {
    limits.validate()?;
    validate_relative(relative_dir)?;
    let mut basis_file = basis.map(|basis| basis.authenticate(root)).transpose()?;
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
        let mut sink = Sink::new(writer, limits, basis)?;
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
    if let (Some(basis), Some(file)) = (basis, basis_file.as_mut()) {
        basis.authenticate_handle(file)?;
        // A replaced/missing path must not leave a newly published file without its basis.
        basis.authenticate(&root)?;
    }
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
    read_checkpoint_controlled(root, pointer, limits, &CheckpointReadControl::default())
}

pub fn read_checkpoint_controlled<T: DeserializeOwned>(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
    control: &CheckpointReadControl,
) -> Result<T> {
    read_checkpoint_with_seed_controlled(
        root,
        pointer,
        limits,
        super::decode::TypedSeed::<T>(std::marker::PhantomData),
        control,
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
    read_checkpoint_with_seed_controlled(
        root,
        pointer,
        limits,
        seed,
        &CheckpointReadControl::default(),
    )
}

/// Cancellation discards the complete candidate; only fully authenticated state is returned.
pub fn read_checkpoint_with_seed_controlled<S, T>(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
    seed: S,
    control: &CheckpointReadControl,
) -> Result<T>
where
    S: for<'de> DeserializeSeed<'de, Value = T>,
{
    control.check()?;
    let mut file = open_authenticated_controlled(root, pointer, limits, control)?;
    let result = decode_authenticated(root, &mut file, pointer, limits, seed, control)?;
    control.check()?;
    Ok(result)
}

pub(super) fn open_authenticated(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<ArtifactFile> {
    open_authenticated_controlled(root, pointer, limits, &CheckpointReadControl::default())
}

pub(super) fn open_authenticated_controlled(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
    control: &CheckpointReadControl,
) -> Result<ArtifactFile> {
    control.check()?;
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
    let mut file = ArtifactFile::open(root, pointer, limits, control)?;
    authenticate(&mut file, pointer, limits)?;
    file.verify_storage(limits)?;
    Ok(file)
}

fn decode_authenticated<S, T>(
    root: &Path,
    file: &mut ArtifactFile,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
    seed: S,
    control: &CheckpointReadControl,
) -> Result<T>
where
    S: for<'de> DeserializeSeed<'de, Value = T>,
{
    let exceeded = Cell::new(false);
    let input = HashReader::new(file, limits, &exceeded);
    let result = (|| {
        let mut source = Source::new_controlled(root, input, limits, control)?;
        let value = super::decode::read_with_seed(&mut source, limits, seed)?;
        source.finish()?.verify(pointer)?;
        Ok(value)
    })();
    if exceeded.get() {
        return Err(CheckpointError::Limit("file bytes"));
    }
    if result.is_ok() {
        file.verify_storage(limits)?;
    }
    result
}
