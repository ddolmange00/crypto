//! Immutable pointers to the exact original seed and auxiliary owners of one resident run.
//! The descriptor alone grants no execution authority; both artifacts must authenticate too.
use std::fs::File;
use std::io::Read;
use std::path::Path;

use crypto_store::ledger::CheckpointFile;
use serde::{Deserialize, Serialize};

use super::{ResidentGenesis, refuse};
use crate::replay::ReplayError;

const SCHEMA: &str = "crypto.v3.ResidentOriginalInputs.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResidentOrigin {
    schema: String,
    genesis: ResidentGenesis,
    seed: CheckpointFile,
    auxiliary: CheckpointFile,
}

impl ResidentOrigin {
    pub fn create(
        genesis: ResidentGenesis,
        seed: CheckpointFile,
        auxiliary: CheckpointFile,
    ) -> Result<Self, ReplayError> {
        let out = Self {
            schema: SCHEMA.into(),
            genesis,
            seed,
            auxiliary,
        };
        out.validate()?;
        Ok(out)
    }

    pub fn genesis(&self) -> &ResidentGenesis {
        &self.genesis
    }
    pub fn seed(&self) -> &CheckpointFile {
        &self.seed
    }
    pub fn auxiliary(&self) -> &CheckpointFile {
        &self.auxiliary
    }

    fn validate(&self) -> Result<(), ReplayError> {
        self.genesis.validate_match(&self.genesis)?;
        if self.schema != SCHEMA || self.seed.path == self.auxiliary.path {
            return Err(refuse("original input descriptor schema/pointers differ"));
        }
        for file in [&self.seed, &self.auxiliary] {
            if file.bytes == 0
                || file.path.len() > 1024
                || file.path.is_empty()
                || file.path.contains(['\\', ':'])
                || file.path.starts_with('/')
                || file.path.split('/').any(|p| {
                    p.is_empty() || p == "." || p == ".." || p.chars().any(char::is_control)
                })
            {
                return Err(refuse("original input pointer is not confined/bounded"));
            }
        }
        Ok(())
    }

    pub fn read(path: &Path, max_bytes: usize) -> Result<Self, ReplayError> {
        Self::read_handle(&mut File::open(path).map_err(refuse)?, max_bytes)
    }

    fn read_handle(file: &mut File, max_bytes: usize) -> Result<Self, ReplayError> {
        let limit = u64::try_from(max_bytes)
            .map_err(refuse)?
            .checked_add(1)
            .ok_or_else(|| refuse("original descriptor budget overflow"))?;
        if max_bytes == 0 {
            return Err(refuse("zero original descriptor budget"));
        }
        let mut bytes = Vec::new();
        Read::by_ref(file)
            .take(limit)
            .read_to_end(&mut bytes)
            .map_err(refuse)?;
        if bytes.len() > max_bytes {
            return Err(refuse("original descriptor byte budget"));
        }
        let out: Self = serde_json::from_slice(&bytes).map_err(refuse)?;
        out.validate()?;
        Ok(out)
    }

    /// Atomically publish a fsynced complete descriptor without replacing an existing origin.
    /// Exact existing bytes are revalidated and synced. Caller owns the directory and preflight.
    pub fn publish(&self, path: &Path, max_bytes: usize) -> Result<bool, ReplayError> {
        self.validate()?;
        let bytes = serde_json::to_vec(self)?;
        if max_bytes == 0 || bytes.len() > max_bytes {
            return Err(refuse("original descriptor byte budget"));
        }
        super::identity::publish_descriptor(path, &bytes, |existing| {
            if Self::read_handle(existing, max_bytes)? != *self {
                return Err(refuse("original input descriptor changed"));
            }
            Ok(())
        })
    }
}
