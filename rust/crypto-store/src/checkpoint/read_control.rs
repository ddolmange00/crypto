//! Caller-owned cancellation of read-only authentication/decoding. No global state or watcher.
use std::io::{self, Read, Seek, SeekFrom};
use std::sync::Arc;

/// The probe can only refuse work; it cannot change bytes, budgets or authentication.
/// Callers may share a throttled stop probe across original, basis and packed reads.
#[derive(Clone, Default)]
pub struct CheckpointReadControl(Option<Arc<dyn Fn() -> io::Result<()> + Send + Sync>>);

impl CheckpointReadControl {
    pub fn new(probe: impl Fn() -> io::Result<()> + Send + Sync + 'static) -> Self {
        Self(Some(Arc::new(probe)))
    }

    pub fn check(&self) -> io::Result<()> {
        match &self.0 {
            Some(probe) => probe(),
            None => Ok(()),
        }
    }

    /// An IO decoder may otherwise turn a failed read into an ordinary torn tail. Keep a
    /// refusal observable after that decoder returns, even for a one-shot caller probe.
    pub(crate) fn latch_refusal(&self) -> Self {
        use std::sync::atomic::{AtomicBool, Ordering};
        if self.0.is_none() {
            return Self::default();
        }
        let source = self.clone();
        let refused = AtomicBool::new(false);
        Self::new(move || {
            if refused.load(Ordering::Relaxed) {
                return Err(io::Error::other("authenticated read previously cancelled"));
            }
            source
                .check()
                .inspect_err(|_| refused.store(true, Ordering::Relaxed))
        })
    }
}

pub(crate) struct ControlledReader<R> {
    pub(super) inner: R,
    control: CheckpointReadControl,
}

impl<R> ControlledReader<R> {
    pub(crate) fn new(inner: R, control: CheckpointReadControl) -> Self {
        Self { inner, control }
    }

    fn check(&self) -> io::Result<()> {
        // read_exact retries Interrupted. A stop must escape instead of spinning forever.
        self.control.check().map_err(io::Error::other)
    }
}

impl<R: Read> Read for ControlledReader<R> {
    fn read(&mut self, bytes: &mut [u8]) -> io::Result<usize> {
        self.check()?;
        let count = self.inner.read(bytes)?;
        self.check()?;
        Ok(count)
    }
}

impl<R: Seek> Seek for ControlledReader<R> {
    fn seek(&mut self, position: SeekFrom) -> io::Result<u64> {
        self.check()?;
        let next = self.inner.seek(position)?;
        self.check()?;
        Ok(next)
    }
}
