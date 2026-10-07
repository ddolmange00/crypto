//! Actual Tokio terminal tasks; no network, transport restart or operational stores.
use super::*;
type TestResult = Result<(), Box<dyn std::error::Error>>;

#[tokio::test]
async fn panic_and_early_return_reap_original_owner_after_bounded_queue() -> TestResult {
    for panics in [false, true] {
        let live = LivePolicy::initial();
        let worker = TransportWorker::Rest(RestEndpoint::AggTrades);
        let mut tasks = WorkerTasks::new(&live);
        let (sender, mut receiver) = mpsc::channel(live.transport.channel_capacity);
        let before = Ts(1_719_792_000_000_000);
        tasks.spawn(worker, async move {
            for index in 0..2 {
                let input = IngestInput::RestFailed {
                    endpoint: RestEndpoint::AggTrades,
                    symbol: crypto_domain::symbol::CORE_SYMBOLS[index],
                    detail: format!("original page failure {index}"),
                    at: before,
                };
                assert!(sender.send(input).await.is_ok());
            }
            if panics {
                panic!("actual bounded receive-worker panic");
            }
        })?;
        let joined = tasks.join_next().await.ok_or("original terminal handle")?;
        let failed_at = before.checked_add(crypto_domain::num::Dur::SECOND)?;
        tasks.record_join(joined, failed_at, receiver.len())?;
        assert!(tasks.take_completed_inputs().is_empty());
        assert!(tasks.is_draining_original_inputs());
        for expected in 0..2 {
            let input = receiver.recv().await.ok_or("original queued input")?;
            match input {
                IngestInput::RestFailed {
                    symbol, at, detail, ..
                } => {
                    assert_eq!(symbol, crypto_domain::symbol::CORE_SYMBOLS[expected]);
                    assert_eq!(at, before, "receipt cannot shift to restart time");
                    assert_eq!(detail, format!("original page failure {expected}"));
                }
                _ => return Err("original FIFO input changed".into()),
            }
            tasks.received_original_input();
            if expected == 0 {
                assert!(tasks.take_completed_inputs().is_empty());
            }
        }
        let mut completions = tasks.take_completed_inputs();
        assert_eq!(completions.len(), 1);
        match completions.pop().ok_or("typed original completion")? {
            IngestInput::WorkerTerminated {
                worker: original,
                cause,
                at,
            } => {
                assert_eq!(original, worker);
                assert_eq!(at, failed_at);
                assert_eq!(
                    cause,
                    if panics {
                        WorkerTermination::Panicked
                    } else {
                        WorkerTermination::UnexpectedReturn
                    }
                );
            }
            _ => return Err("completion was not a lifecycle fact".into()),
        }
        assert!(!tasks.is_draining_original_inputs());
        let core = RecorderCore::new(live.clone(), RecorderPolicy::initial(), failed_at);
        assert!(
            tasks.read_due(&core, failed_at).is_empty(),
            "no immediate retry"
        );
        let retry = failed_at.checked_add(live.transport.reconnect_backoff_start)?;
        assert_eq!(tasks.read_due(&core, retry), vec![worker]);
        tasks.spawn(worker, std::future::pending::<()>())?;
        assert!(tasks.spawn(worker, std::future::pending::<()>()).is_err());
        assert!(
            tasks.read_due(&core, retry).is_empty(),
            "only one original task owner"
        );
        tasks.shutdown().await;
    }
    Ok(())
}

#[tokio::test]
async fn repeated_terminal_tasks_use_existing_capped_backoff_without_ready_assumption() -> TestResult
{
    let live = LivePolicy::initial();
    let worker = TransportWorker::Hyperliquid;
    let mut tasks = WorkerTasks::new(&live);
    let started = Ts(1_719_792_000_000_000);
    let core = RecorderCore::new(live.clone(), RecorderPolicy::initial(), started);
    let mut at = started;
    let mut original_backoff = ReconnectBackoff::new(&live.transport);
    for _ in 0..TransportWorker::COUNT {
        tasks.spawn(worker, async {})?;
        let joined = tasks.join_next().await.ok_or("terminal worker")?;
        tasks.record_join(joined, at, 0)?;
        assert_eq!(tasks.take_completed_inputs().len(), 1);
        let delay = original_backoff.next_delay();
        let due = at.checked_add(delay)?;
        assert!(tasks.read_due(&core, Ts(due.0 - 1)).is_empty());
        assert_eq!(tasks.read_due(&core, due), vec![worker]);
        assert!(delay <= live.transport.reconnect_backoff_cap);
        // Restart success itself supplies no healthy source and must not reset exception debt.
        at = due;
    }
    let mut foreign = JoinSet::new();
    foreign.spawn(async {});
    let unowned = foreign
        .join_next_with_id()
        .await
        .ok_or("foreign completion")?;
    assert!(tasks.record_join(unowned, at, 0).is_err());
    tasks.shutdown().await;
    Ok(())
}
