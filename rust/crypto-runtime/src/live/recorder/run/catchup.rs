//! Cooperative admission between atomic native cuts; no additional task or timer.
use crate::live::error::LiveError;
use tokio::sync::watch;

pub(super) fn advance_and_prepare(
    driver: &mut impl super::driver::RecorderLoopDriver,
    clock: &dyn crate::live::clock::WallClock,
) -> Result<Option<crate::live::ingest::ClosedMinutePollCommand>, LiveError> {
    if driver.read_stop_requested()? {
        return Ok(None);
    }
    driver.advance(clock.read_now())?;
    if driver.read_stop_requested()? {
        return Ok(None);
    }
    driver
        .prepare_closed_minute_poll(clock.read_now())
        .map(Some)
}

pub(super) async fn advance_closed_minutes(
    limit: u16,
    stop: &watch::Receiver<bool>,
    mut advance: impl FnMut() -> Result<bool, LiveError>,
) -> Result<(), LiveError> {
    for _ in 0..limit {
        // The recorder and its stop watcher are sibling futures in one select. Reading
        // stop alone cannot observe a signal from a sibling that has never been polled.
        tokio::task::yield_now().await;
        if *stop.borrow() || stop.has_changed().is_err() {
            break;
        }
        if !advance()? {
            break;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::super::driver::RecorderLoopDriver;
    use super::*;
    use crate::live::recorder::core::{RecorderCore, RecorderTick};
    use crate::live::{
        endpoint::WsRoute,
        ingest::{ClosedMinutePollCommand, IngestInput},
    };
    use crypto_domain::num::Ts;
    use std::{collections::BTreeMap, path::PathBuf};

    struct StopAfterCut {
        stop_file: PathBuf,
        completed: usize,
        polls: usize,
    }

    impl RecorderLoopDriver for StopAfterCut {
        fn read_stop_requested(&self) -> Result<bool, LiveError> {
            self.stop_file
                .try_exists()
                .map_err(|error| LiveError::frame(error.to_string()))
        }
        fn advance(&mut self, _: Ts) -> Result<(), LiveError> {
            self.completed += 1;
            std::fs::write(&self.stop_file, b"operator stop at completed cut")
                .map_err(|error| LiveError::frame(error.to_string()))
        }
        fn prepare_closed_minute_poll(
            &mut self,
            _: Ts,
        ) -> Result<ClosedMinutePollCommand, LiveError> {
            self.polls += 1;
            Ok(ClosedMinutePollCommand::Ordinary)
        }
        fn read_core(&self) -> Result<&RecorderCore, LiveError> {
            Err(LiveError::frame("test has no transport/core"))
        }
        fn read_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError> {
            Err(LiveError::frame("test has no transport/core"))
        }
        fn prepare_transport(&mut self, _: Ts) -> Result<BTreeMap<WsRoute, u64>, LiveError> {
            Err(LiveError::frame("test must not start public intake"))
        }
        fn apply_input(&mut self, _: IngestInput) -> Result<(), LiveError> {
            Err(LiveError::frame("test must not admit another input"))
        }
        fn evaluate(&mut self, _: Ts) -> Result<RecorderTick, LiveError> {
            Err(LiveError::frame("test must not evaluate another input"))
        }
    }

    #[test]
    fn operator_stop_during_advance_prevents_the_next_admission_checkpoint()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let mut driver = StopAfterCut {
            stop_file: root.path().join("stop"),
            completed: 0,
            polls: 0,
        };
        let clock = crate::live::clock::SystemWallClock;
        assert!(advance_and_prepare(&mut driver, &clock)?.is_none());
        assert_eq!((driver.completed, driver.polls), (1, 0));
        assert_eq!(
            std::fs::read(&driver.stop_file)?,
            b"operator stop at completed cut"
        );
        assert!(advance_and_prepare(&mut driver, &clock)?.is_none());
        assert_eq!((driver.completed, driver.polls), (1, 0));
        Ok(())
    }

    #[tokio::test]
    async fn sibling_stop_interrupts_ready_catchup_at_a_completed_cut() {
        let (sender, stop) = watch::channel(false);
        let (first, completed) = tokio::sync::oneshot::channel();
        let mut first = Some(first);
        let mut cuts = 0;
        {
            let run = advance_closed_minutes(1500, &stop, || {
                cuts += 1;
                if let Some(first) = first.take() {
                    first.send(()).unwrap();
                }
                Ok(true) // Work stays ready; there is no transport await to rescue fairness.
            });
            tokio::pin!(run);
            let supervisor = async {
                completed.await.unwrap();
                sender.send_replace(true);
            };
            tokio::pin!(supervisor);
            tokio::select! {
                biased;
                result = &mut run => { result.unwrap(); panic!("catchup outran stop supervisor"); },
                () = &mut supervisor => run.await.unwrap(),
            }
        }
        assert_eq!(
            cuts, 1,
            "finish the current cut, admit no later cut after stop"
        );
    }
}
