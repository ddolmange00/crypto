//! Authenticated, bounded Arrow IPC/ZSTD native state. The store knows serialization structure,
//! not trading owners. Typed scalar columns preserve all bits without a whole JSON value/byte copy.
mod artifact;
mod columns;
mod decode;
mod encode;
mod encoding_observation;
mod framing;
mod token;

pub use artifact::{
    read_checkpoint, read_checkpoint_with_seed, write_checkpoint, write_checkpoint_observed,
};
pub use encoding_observation::{
    CheckpointEncodingObservation, EncodingFailureLocation, EncodingPhaseUsage,
    EncodingStructUsage, EncodingTokenUsage,
};

pub const SNAPSHOT_TAG: &str = "crypto.v3.KernelStateArtifact.v1";

#[derive(Debug, thiserror::Error)]
pub enum CheckpointError {
    #[error("checkpoint IO: {0}")]
    Io(#[from] std::io::Error),
    #[error("checkpoint Arrow: {0}")]
    Arrow(#[from] arrow::error::ArrowError),
    #[error("checkpoint format: {0}")]
    Format(String),
    #[error("checkpoint limit: {0}")]
    Limit(&'static str),
}
impl serde::ser::Error for CheckpointError {
    fn custom<T: std::fmt::Display>(message: T) -> Self {
        Self::Format(message.to_string())
    }
}
impl serde::de::Error for CheckpointError {
    fn custom<T: std::fmt::Display>(message: T) -> Self {
        Self::Format(message.to_string())
    }
}
pub type Result<T> = std::result::Result<T, CheckpointError>;

/// Explicit caller-owned resource limits. No artifact may supply or raise its own limits.
/// The architecture's 8 MB checkpoint size is an alert threshold, not a silent truncation rule.
#[derive(Debug, Clone, Copy)]
pub struct CheckpointLimits {
    pub max_file_bytes: u64,
    pub max_frame_bytes: u64,
    pub max_frame_uncompressed_bytes: u64,
    pub max_tokens: u64,
    pub max_text_bytes: u64,
    pub max_scalar_bytes: usize,
    pub max_depth: usize,
    pub frame_rows: usize,
    pub frame_text_bytes: usize,
}
impl CheckpointLimits {
    pub fn validate(self) -> Result<()> {
        if self.max_file_bytes == 0
            || self.max_frame_bytes == 0
            || self.max_frame_bytes > self.max_file_bytes
            || self.max_frame_uncompressed_bytes == 0
            || self.max_tokens == 0
            || self.max_text_bytes == 0
            || self.max_scalar_bytes == 0
            || self.max_depth == 0
            || self.frame_rows == 0
            || self.frame_rows as u64 > self.max_tokens
            || self.frame_text_bytes == 0
            || self.max_scalar_bytes > self.frame_text_bytes
            || self.frame_text_bytes as u64 > self.max_frame_uncompressed_bytes
        {
            return Err(CheckpointError::Limit("invalid caller budgets"));
        }
        Ok(())
    }
}
