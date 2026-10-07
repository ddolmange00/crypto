//! Public decoder/dequeue observations retain pending input and open mark recurrence.
#![cfg(feature = "live")]
use crypto_data::barrier::BarrierPolicy;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_runtime::live::endpoint::{PublicRestRequest, RestEndpoint, WsRoute, WsStreamKind};
use crypto_runtime::live::error::LiveError;
use crypto_runtime::live::ingest::IngestInput;
use crypto_runtime::live::normalize::rest::decode_rest_body;
use crypto_runtime::live::policy::LivePolicy;
use crypto_runtime::live::recorder::{
    RecorderPolicy,
    core::{RecorderCore, RollupSink},
    inputs::{DecisionInputPolicy, DecisionInputs},
};
use crypto_runtime::live::rollup::TradeMinute;
use crypto_runtime::live::transport::ws::WsDelivery;
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow};
use crypto_store::tape::TapeRecord;
use serde_json::json;
use std::collections::BTreeSet;
type Fallible<T = ()> = Result<T, Box<dyn std::error::Error>>;
const START: i64 = 1_704_067_200_000_000;
struct Capture;
// Synthetic test authority: the recorder owns ordering; this fixture grants no durable lease.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for Capture {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum)
    }
}
impl RollupSink for Capture {
    fn write_ahead(&mut self, _: &TapeRecord) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_bar(&mut self, _: Symbol, _: BarRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_mark(&mut self, _: Symbol, _: MarkRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_trade_minute(&mut self, _: Symbol, _: TradeMinute) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_open_interest(&mut self, _: Symbol, _: OpenInterestRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_premium(&mut self, _: Symbol, _: PremiumRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_context(
        &mut self,
        _: crypto_runtime::live::recorder::context::ContextRow,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn release_due(&mut self, _: Ts) -> Result<(), LiveError> {
        Ok(())
    }
}
fn policy() -> DecisionInputPolicy {
    let recorder = RecorderPolicy::initial();
    DecisionInputPolicy {
        barrier: BarrierPolicy::INITIAL,
        max_pending_events: 128,
        max_pending_bytes: 256 * 1024,
        retained_minutes: 16,
        official_mark_window: recorder.mark_official_window,
        mark_close_grace: recorder.rollup_close_grace,
    }
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 100_000,
    }
}
fn sample(source: Ts, receipt: Ts, price: &str) -> IngestInput {
    IngestInput::WsFrame {route:WsRoute::Market,epoch:1,delivery:WsDelivery {received_at:receipt,text:json!({"stream":"btcusdt@markPrice@1s","data":{"e":"markPriceUpdate","s":"BTCUSDT","E":source.0/1000,"p":price,"i":"100","r":"0.0001","T":(START+8*60*Dur::MINUTE.0)/1000}}).to_string()}}
}
fn observe(core: &mut RecorderCore, inputs: &mut DecisionInputs, input: IngestInput) -> Fallible {
    core.apply_input_observed(input, &mut Capture, inputs)?;
    Ok(())
}
fn prefix() -> Fallible<(RecorderCore, DecisionInputs)> {
    let mut core = RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(START - Dur::MINUTE.0),
    );
    let mut inputs = DecisionInputs::new(Ts(START), policy())?;
    observe(
        &mut core,
        &mut inputs,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(START - Dur::MINUTE.0),
        },
    )?;
    for (seconds, price) in [(-50, "100"), (10, "105"), (20, "110"), (30, "101")] {
        let at = Ts(START + seconds * Dur::SECOND.0);
        observe(&mut core, &mut inputs, sample(at, Ts(at.0 + 1000), price))?;
    }
    let receipt = Ts(START + Dur::MINUTE.0 + Dur::SECOND.0);
    let request = PublicRestRequest::klines_1m(Symbol::BTC, 2)?;
    let body = json!([[
        START / 1000,
        "100",
        "110",
        "90",
        "101",
        "1",
        (START + Dur::MINUTE.0) / 1000 - 1,
        "100",
        1,
        "0.5",
        "50",
        "0"
    ]]);
    observe(
        &mut core,
        &mut inputs,
        IngestInput::RestPolled {
            endpoint: RestEndpoint::Klines1m,
            symbol: Symbol::BTC,
            frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
            trade_poll: None,
            at: receipt,
        },
    )?;
    Ok((core, inputs))
}

#[test]
fn pending_bar_and_open_mark_json_restore_continue_identical_native_cut() -> Fallible {
    let (mut left_core, mut left) = prefix()?;
    let (mut right_core, _) = prefix()?;
    let at = Ts(START + Dur::MINUTE.0 + 2 * Dur::SECOND.0);
    let saved = left.capture_snapshot_checked(at, limits())?;
    assert_eq!(
        saved
            .pending
            .iter()
            .filter(|row| matches!(
                row.body,
                crypto_runtime::kernel::event::EventPayload::Bar(_)
            ))
            .count(),
        1
    );
    assert!(saved.pending.iter().all(|row| matches!(
        row.body,
        crypto_runtime::kernel::event::EventPayload::Bar(_)
            | crypto_runtime::kernel::event::EventPayload::TradeMinute(_)
            | crypto_runtime::kernel::event::EventPayload::Liquidation(
                crypto_runtime::kernel::event::LiquidationFact::Minute { .. }
            )
    )));
    assert_eq!(
        saved
            .pending
            .iter()
            .filter(|row| matches!(row.body,
        crypto_runtime::kernel::event::EventPayload::Liquidation(
            crypto_runtime::kernel::event::LiquidationFact::Minute { open_time, .. })
            if open_time == Ts(START)))
            .count(),
        1
    );
    let encoded = serde_json::to_vec(&saved)?;
    let mut right = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&encoded)?,
        at,
        Ts(START),
        policy(),
        limits(),
    )?;
    assert_eq!(
        serde_json::to_vec(&right.capture_snapshot_checked(at, limits())?)?,
        encoded
    );
    let receipt = Ts(at.0 + 500_000);
    for (core, inputs) in [(&mut left_core, &mut left), (&mut right_core, &mut right)] {
        observe(
            core,
            inputs,
            sample(Ts(START + 40 * Dur::SECOND.0), receipt, "108"),
        )?;
    }
    let due = Ts(START + Dur::MINUTE.0 + policy().mark_close_grace.0 + 3 * Dur::SECOND.0);
    left.close_due_marks(due, || Ok(100))?;
    right.close_due_marks(due, || Ok(100))?;
    let left_step = left.prepare(due)?.ok_or("native cut")?;
    let right_step = right.prepare(due)?.ok_or("restored cut")?;
    assert_eq!(
        left_step
            .payloads
            .values()
            .filter(|body| matches!(body, crypto_runtime::kernel::event::EventPayload::Bar(_)))
            .count(),
        1
    );
    assert_eq!(
        left_step
            .payloads
            .values()
            .filter(|body| matches!(body,
        crypto_runtime::kernel::event::EventPayload::Liquidation(
            crypto_runtime::kernel::event::LiquidationFact::Minute { open_time, .. })
            if *open_time == Ts(START)))
            .count(),
        1
    );
    assert_eq!(
        crypto_runtime::decision_tape::encode_step(&left_step)?,
        crypto_runtime::decision_tape::encode_step(&right_step)?
    );
    assert!(left_step.payloads.values().any(|body|matches!(body,crypto_runtime::kernel::event::EventPayload::Mark(mark) if mark.ws.is_some())));
    assert_eq!(
        serde_json::to_vec(&left.capture_snapshot_checked(due, limits())?)?,
        serde_json::to_vec(&right.capture_snapshot_checked(due, limits())?)?
    );
    Ok(())
}

#[test]
fn input_snapshot_rejects_changed_owner_policy_receipts_and_duplicate_history() -> Fallible {
    let (_, inputs) = prefix()?;
    let at = Ts(START + Dur::MINUTE.0 + 2 * Dur::SECOND.0);
    let dto = inputs.capture_snapshot_checked(at, limits())?;
    let mut changed = policy();
    changed.max_pending_events += 1;
    assert!(
        DecisionInputs::restore_snapshot_checked(dto.clone(), at, Ts(START), changed, limits())
            .is_err()
    );
    assert!(
        DecisionInputs::restore_snapshot_checked(
            dto.clone(),
            at,
            Ts(START - Dur::MINUTE.0),
            policy(),
            limits()
        )
        .is_err()
    );
    assert!(
        DecisionInputs::restore_snapshot_checked(
            dto.clone(),
            Ts(at.0 - 1),
            Ts(START),
            policy(),
            limits()
        )
        .is_err()
    );
    assert!(
        inputs
            .capture_snapshot_checked(
                at,
                SnapshotLimits {
                    max_entries: 1,
                    max_string_bytes: 1
                }
            )
            .is_err()
    );
    let original = serde_json::to_value(&dto)?;
    for case in 0..4 {
        let mut bad = original.clone();
        match case {
            0 => {
                let row = bad["pending"][0].clone();
                bad["pending"]
                    .as_array_mut()
                    .ok_or("pending array")?
                    .push(row);
            }
            1 => {
                let row = bad["bars"][0].clone();
                bad["bars"].as_array_mut().ok_or("bar array")?.push(row);
            }
            2 => bad["pending"][0]["envelope"]["received_at"] = json!(START),
            _ => bad["bars"][0][2] = json!("00".repeat(32)),
        }
        assert!(
            DecisionInputs::restore_snapshot_checked(
                serde_json::from_value(bad)?,
                at,
                Ts(START),
                policy(),
                limits()
            )
            .is_err()
        );
    }
    Ok(())
}
