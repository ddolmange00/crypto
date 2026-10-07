//! Preset stop validates binding before constructing any transport or executing IO.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::{clock::WallClock, recorder::run::execute_decision_recorder_from_core};
use std::sync::Arc;
struct Fixed(Ts);
impl WallClock for Fixed {
    fn read_now(&self) -> Ts {
        self.0
    }
}
struct NoWrites {
    accepted: AcceptCut,
    writes: usize,
}
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for NoWrites {
    fn allocate_ingest_sequence(&mut self, _: u64, _: Ts) -> Result<u64, LiveError> {
        self.writes += 1;
        Err(LiveError::Sink {
            detail: "preset-stop unexpectedly allocated sequence".into(),
        })
    }
}
impl DecisionCutSink for NoWrites {
    fn write_decision_cut(&mut self, rows: &[TapeRecord]) -> Result<TapeReceipt, LiveError> {
        self.writes += 1;
        self.accepted.write_decision_cut(rows)
    }
}
macro_rules! forbid {($name:ident,$($arg:ident:$ty:ty),*)=>{fn $name(&mut self,$($arg:$ty),*)->Result<(),LiveError>{$(let _=$arg;)*self.writes+=1;Err(LiveError::Sink{detail:"preset-stop unexpectedly invoked sink".into()})}}}
impl RollupSink for NoWrites {
    forbid!(write_ahead,row:&TapeRecord);
    forbid!(record_bar,s:Symbol,row:BarRow);
    forbid!(record_mark,s:Symbol,row:MarkRow);
    forbid!(record_trade_minute,s:Symbol,row:TradeMinute);
    forbid!(record_open_interest,s:Symbol,row:OpenInterestRow);
    forbid!(record_premium,s:Symbol,row:PremiumRow);
    forbid!(record_context,row:crypto_runtime::live::recorder::context::ContextRow);
    forbid!(release_due,at:Ts);
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 100_000,
    }
}
#[test]
fn preset_stop_preserves_owners_and_sink_but_still_refuses_policy_and_session_binding()
-> Fallible<()> {
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    for mismatch in 0..3 {
        let config = kernel_config()?;
        let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
        let mut core = core();
        let mut accepted = AcceptCut::new()?;
        let mut input_policy = policy();
        if mismatch == 2 {
            input_policy.official_mark_window.0 += 1;
        }
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy)?;
        let cut = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
        assert!(session.execute_ready(&mut core, &mut accepted, cut)?);
        let core_before = serde_json::to_vec(&core.capture_snapshot_checked(cut, limits())?)?;
        let session_before =
            serde_json::to_vec(&session.capture_snapshot_checked(&core, cut, limits())?)?;
        let rows_before = accepted.records.len();
        let mut sink = NoWrites {
            accepted,
            writes: 0,
        };
        let mut run_policy = RecorderPolicy::initial();
        if mismatch == 1 {
            run_policy.mark_official_window.0 += 1;
        }
        let (_stop_sender, stop) = tokio::sync::watch::channel(true);
        let result = runtime.block_on(execute_decision_recorder_from_core(
            LivePolicy::initial(),
            run_policy,
            &mut sink,
            Arc::new(Fixed(cut)),
            stop,
            &mut session,
            &mut core,
        ));
        if mismatch == 0 {
            assert!(result.is_ok());
        } else {
            let error = result.err().ok_or("binding unexpectedly accepted")?;
            assert!(
                error.to_string().contains("policy differs")
                    || error.to_string().contains("binding differs"),
                "{error}"
            );
        }
        assert_eq!(sink.writes, 0);
        assert_eq!(sink.accepted.records.len(), rows_before);
        assert_eq!(
            serde_json::to_vec(&core.capture_snapshot_checked(cut, limits())?)?,
            core_before
        );
        assert_eq!(
            serde_json::to_vec(&session.capture_snapshot_checked(&core, cut, limits())?)?,
            session_before
        );
    }
    Ok(())
}
