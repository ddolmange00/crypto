//! Small immutable genesis descriptor. Bound the file before decoding and never replace it.
use super::refuse;
use crate::replay::ReplayError;
use crypto_domain::fingerprint::{RunKey, SemanticFingerprint};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_store::ledger::LedgerReader;
use serde::{Deserialize, Serialize};
use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

const SCHEMA: &str = "crypto.v3.ResidentGenesis.v1";
const KEY_TAG: &str = "crypto.v3.ResidentRunIdentity.v1";
static STAGING_SEQUENCE: AtomicU64 = AtomicU64::new(0);

struct DescriptorStaging(PathBuf);
impl Drop for DescriptorStaging {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResidentSourceIdentity {
    pub symbol: Symbol,
    pub history_start: Ts,
    pub history: Digest32,
    pub context: Digest32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Identity {
    seed_at: Ts,
    venue: Venue,
    sources: Vec<ResidentSourceIdentity>,
    fingerprint: SemanticFingerprint,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResidentGenesis {
    schema: String,
    identity: Identity,
    run_key: RunKey,
}

impl ResidentGenesis {
    pub(super) fn capture(
        seed_at: Ts,
        venue: Venue,
        sources: Vec<ResidentSourceIdentity>,
        fingerprint: SemanticFingerprint,
    ) -> Result<Self, ReplayError> {
        let identity = Identity {
            seed_at,
            venue,
            sources,
            fingerprint,
        };
        let run_key = RunKey(canonical_digest(KEY_TAG, &identity)?);
        let out = Self {
            schema: SCHEMA.into(),
            identity,
            run_key,
        };
        out.validate()?;
        Ok(out)
    }
    pub fn run_key(&self) -> RunKey {
        self.run_key
    }
    pub fn seed_at(&self) -> Ts {
        self.identity.seed_at
    }
    pub fn sources(&self) -> &[ResidentSourceIdentity] {
        &self.identity.sources
    }
    pub fn fingerprint(&self) -> &SemanticFingerprint {
        &self.identity.fingerprint
    }

    fn validate(&self) -> Result<(), ReplayError> {
        if self.schema != SCHEMA
            || self.identity.venue != Venue::BinanceUm
            || !Tf::M1.is_bar_open(self.identity.seed_at)?
            || self
                .identity
                .sources
                .iter()
                .map(|s| s.symbol)
                .collect::<Vec<_>>()
                != CORE_SYMBOLS
            || self.identity.sources.iter().any(|s| {
                s.history_start >= self.identity.seed_at
                    || !Tf::M1.is_bar_open(s.history_start).unwrap_or(false)
            })
            || self.run_key != RunKey(canonical_digest(KEY_TAG, &self.identity)?)
        {
            return Err(refuse("resident genesis identity/schema mismatch"));
        }
        Ok(())
    }

    pub fn validate_match(&self, actual: &Self) -> Result<(), ReplayError> {
        self.validate()?;
        actual.validate()?;
        if self != actual {
            return Err(refuse("original resident genesis/source/config changed"));
        }
        Ok(())
    }

    pub fn validate_ledger(&self, ledger: &LedgerReader) -> Result<(), ReplayError> {
        self.validate()?;
        if ledger.meta().genesis != self.run_key {
            return Err(refuse("resident ledger genesis differs"));
        }
        Ok(())
    }

    pub fn read(path: &Path, max_bytes: usize) -> Result<Self, ReplayError> {
        Self::read_handle(&mut File::open(path).map_err(refuse)?, max_bytes)
    }

    fn read_handle(file: &mut File, max_bytes: usize) -> Result<Self, ReplayError> {
        if max_bytes == 0 {
            return Err(refuse("zero resident descriptor budget"));
        }
        let limit = u64::try_from(max_bytes)
            .map_err(refuse)?
            .checked_add(1)
            .ok_or_else(|| refuse("resident descriptor budget overflow"))?;
        let mut bytes = Vec::new();
        Read::by_ref(file)
            .take(limit)
            .read_to_end(&mut bytes)
            .map_err(refuse)?;
        if bytes.len() > max_bytes {
            return Err(refuse("resident descriptor exceeds caller budget"));
        }
        let value: Self = serde_json::from_slice(&bytes).map_err(refuse)?;
        value.validate()?;
        Ok(value)
    }

    /// Returns false for the exact existing descriptor, true for a new fsynced file.
    /// A torn file is preserved and rejected. Directory creation/retention belongs to the caller.
    pub fn publish(&self, path: &Path, max_bytes: usize) -> Result<bool, ReplayError> {
        self.validate()?;
        let bytes = crypto_domain::canonical::encode_canonical(&serde_json::to_value(self)?)
            .map_err(refuse)?;
        if max_bytes == 0 || bytes.len() > max_bytes {
            return Err(refuse("resident descriptor exceeds caller budget"));
        }
        publish_descriptor(path, &bytes, |existing| {
            Self::read_handle(existing, max_bytes)?.validate_match(self)
        })
    }
}

/// The final name appears only after the complete staging file has been synced.
/// The guard owns only a staging file successfully created by this invocation.
pub(super) fn publish_descriptor(
    path: &Path,
    bytes: &[u8],
    validate_existing: impl FnOnce(&mut File) -> Result<(), ReplayError>,
) -> Result<bool, ReplayError> {
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    let id = STAGING_SEQUENCE.fetch_add(1, Ordering::Relaxed);
    let staged = parent.join(format!(
        ".resident-descriptor-{}-{id}.partial",
        std::process::id()
    ));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&staged)
        .map_err(refuse)?;
    let staging = DescriptorStaging(staged);
    file.write_all(bytes).map_err(refuse)?;
    file.sync_all().map_err(refuse)?;
    drop(file);
    match std::fs::hard_link(&staging.0, path) {
        Ok(()) => {
            let final_file = OpenOptions::new()
                .read(true)
                .write(true)
                .open(path)
                .map_err(refuse)?;
            sync_descriptor(&final_file, path)?;
            Ok(true)
        }
        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
            let mut existing = OpenOptions::new()
                .read(true)
                .write(true)
                .open(path)
                .map_err(refuse)?;
            validate_existing(&mut existing)?;
            sync_descriptor(&existing, path)?;
            Ok(false)
        }
        Err(error) => Err(refuse(error)),
    }
}

fn sync_descriptor(file: &File, path: &Path) -> Result<(), ReplayError> {
    file.sync_all().map_err(refuse)?;
    // Same platform contract as crypto-store retention/checkpoint publication: on Unix
    // persist the directory entry too. Windows file sync is not a directory fsync claim.
    #[cfg(unix)]
    {
        let parent = path
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or_else(|| Path::new("."));
        File::open(parent)
            .and_then(|dir| dir.sync_all())
            .map_err(refuse)?;
    }
    #[cfg(not(unix))]
    let _ = path;
    Ok(())
}
