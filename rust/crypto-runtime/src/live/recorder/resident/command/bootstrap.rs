//! Cooperative stop on the current assembly thread. No watcher, task or partial owner export.
use super::{LiveError, STOP_FILE_POLL, fail};
use crypto_store::checkpoint::CheckpointReadControl;
use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub(super) struct BootstrapProgress<'a> {
    stop_file: &'a Path,
    pub(super) phase: &'static str,
    entered: Instant,
    read_control: CheckpointReadControl,
}

impl<'a> BootstrapProgress<'a> {
    pub(super) fn new(stop_file: &'a Path) -> Self {
        Self {
            stop_file,
            phase: "configuration",
            entered: Instant::now(),
            read_control: read_stop_control(
                stop_file,
                Duration::from_micros(STOP_FILE_POLL.0 as u64),
            ),
        }
    }

    pub(super) fn read_control(&self) -> CheckpointReadControl {
        self.read_control.clone()
    }

    pub(super) fn enter(&mut self, next: &'static str) -> Result<(), LiveError> {
        let stopped = self.stop_file.try_exists().map_err(fail)?;
        eprintln!(
            "resident bootstrap phase={} elapsed_ms={} next={} stop_requested={}",
            self.phase,
            self.entered.elapsed().as_millis(),
            next,
            stopped
        );
        if stopped {
            return Err(fail(format!(
                "bootstrap stopped after {}; next phase {next} was not started",
                self.phase
            )));
        }
        self.phase = next;
        self.entered = Instant::now();
        Ok(())
    }
}

fn read_stop_control(stop_file: &Path, poll: Duration) -> CheckpointReadControl {
    let stop_file = stop_file.to_path_buf();
    let state = Mutex::new((None::<Instant>, false));
    CheckpointReadControl::new(move || {
        let mut state = state
            .lock()
            .map_err(|_| std::io::Error::other("bootstrap stop probe poisoned"))?;
        if !state.1 && state.0.is_none_or(|last| last.elapsed() >= poll) {
            state.1 = stop_file.try_exists()?;
            state.0 = Some(Instant::now());
            if state.1 {
                eprintln!(
                    "resident bootstrap stopped during authenticated read/recovery; candidate discarded"
                );
            }
        }
        if state.1 {
            Err(std::io::Error::other(
                "resident bootstrap stopped by operator stop file",
            ))
        } else {
            Ok(())
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_read_probe_latches_stop_without_removing_operator_file()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let stop = root.path().join("stop");
        let control = read_stop_control(&stop, Duration::ZERO);
        let dependency = control.clone();
        control.check()?;
        std::fs::write(&stop, b"operator stop")?;
        assert!(dependency.check().is_err());
        assert_eq!(std::fs::read(&stop)?, b"operator stop");
        // Fixture-only removal cannot revive a recovery already cancelled through another owner.
        std::fs::remove_file(&stop)?;
        assert!(control.check().is_err());
        Ok(())
    }
}
