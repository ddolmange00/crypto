//! DTO working-set census, authenticated by the original physical checkpoint pointer.
//! Counts JSON without saving copies; restores only isolated source aggregators, never a kernel.
use super::*;
use crypto_data::bars::{BarAggregator, BarAggregatorSnapshot};
use crypto_runtime::kernel::{
    aux_snapshot::KernelAuxSnapshot, input_snapshot::KernelInputSnapshot,
};

fn aggregation(s: &BarAggregatorSnapshot) -> serde_json::Value {
    serde_json::json!({
        "minutes": s.minutes.len(), "materialized": s.materialized.len(),
        "pending": s.pending.len(), "sealed_ranges": s.sealed.len(),
        "first_retained_us": s.minutes.first().map(|m| m.open_time.0),
        "last_retained_us": s.minutes.last().map(|m| m.open_time.0),
        "boundary_us": s.boundary.map(|at| at.0), "derived_tfs": s.derived_tfs,
    })
}

fn reduced(s: &BarAggregatorSnapshot) -> Result<serde_json::Value, Box<dyn std::error::Error>> {
    let mut owner = BarAggregator::restore_intraday_snapshot_checked(s.clone())?;
    if owner.capture_snapshot() != *s {
        return Err("original aggregator restore changed state".into());
    }
    owner.retain_intraday_inputs();
    owner.apply_retention()?;
    let saved = owner.capture_snapshot();
    let bytes = json_measure(&saved)?.0;
    let restored = BarAggregator::restore_intraday_snapshot_checked(saved.clone())?;
    if restored.capture_snapshot() != saved {
        return Err("intraday aggregator restore changed state".into());
    }
    Ok(
        serde_json::json!({"aggregator": aggregation(&saved), "aggregator_json_bytes": bytes,
        "original_restore_identical": true, "retained_restore_identical": true}),
    )
}

struct Inputs(usize);
impl<'de> Deserialize<'de> for Inputs {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let snapshot = KernelInputSnapshot::deserialize(d)?;
        for s in &snapshot.symbols {
            let retained = reduced(&s.feed.aggregator).map_err(D::Error::custom)?;
            let bytes = json_measure(&s.feed.aggregator)
                .map_err(D::Error::custom)?
                .0;
            println!(
                "{}",
                serde_json::json!({
                    "owner": "trigger_feed", "symbol": s.symbol,
                    "captured_at_us": snapshot.captured_at.0, "aggregator": aggregation(&s.feed.aggregator),
                    "aggregator_json_bytes": bytes, "m1": s.feed.m1.bars.len(),
                    "m5": s.feed.m5.bars.len(), "m15": s.feed.m15.bars.len(),
                    "marks": s.marks.len(), "tracks": s.tracks.len(),
                    "recent_events": s.recent_events.len(),
                    "intraday": retained,
                })
            );
        }
        println!(
            "{}",
            serde_json::json!({"owner": "btc_context", "rows": snapshot.btc_states.len()})
        );
        Ok(Self(snapshot.symbols.len()))
    }
}

struct Auxiliary(usize);
impl<'de> Deserialize<'de> for Auxiliary {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        let snapshot = KernelAuxSnapshot::deserialize(d)?;
        for s in &snapshot.symbols {
            let retained = reduced(&s.five.aggregator).map_err(D::Error::custom)?;
            let bytes = json_measure(&s.five.aggregator)
                .map_err(D::Error::custom)?
                .0;
            let liquidation = json_measure(&s.live_liquidation)
                .map_err(D::Error::custom)?
                .0;
            println!(
                "{}",
                serde_json::json!({
                    "owner": "driver_aux", "symbol": s.symbol, "captured_at_us": snapshot.captured_at.0,
                    "five_aggregator": aggregation(&s.five.aggregator), "five_aggregator_json_bytes": bytes,
                    "five_bars": s.five.bars.len(), "live_liquidation_rows": s.live_liquidation.rows.len(),
                    "live_liquidation_json_bytes": liquidation,
                    "live_liquidation_retained_us": s.live_liquidation.retained_from.map(|at| at.0),
                    "liquidation_next_start_us": s.liquidation.as_ref().map(|r| r.next_start.0),
                    "btc_out": s.btc_out.len(), "outcome_cards": s.outcomes.cards.len(),
                    "outcome_pending": s.outcomes.pending.len(),
                    "intraday": retained,
                })
            );
        }
        Ok(Self(snapshot.symbols.len()))
    }
}

#[derive(Deserialize)]
struct OwnerSections(
    String,
    String,
    crypto_domain::fingerprint::RunKey,
    Ts,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    Inputs,
    Auxiliary,
    IgnoredAny,
);
#[derive(Deserialize)]
struct OwnerFile {
    schema: String,
    sections: OwnerSections,
}

pub(super) fn measure(
    root: &std::path::Path,
    ledger: &LedgerReader,
    anchor: &VerifiedLedgerCheckpoint,
) -> Result<(), Box<dyn std::error::Error>> {
    let started = Instant::now();
    let file: OwnerFile = read_checkpoint(
        &root.join(&config()?.checkpoint_root),
        anchor.file(),
        config()?.artifact(),
    )?;
    let count = crypto_domain::symbol::CORE_SYMBOLS.len();
    if file.schema != "crypto.v3.KernelStateCompanionFile.v2"
        || file.sections.0 != "crypto.v3.KernelStateSections.v1"
        || file.sections.2 != ledger.meta().genesis
        || file.sections.8.0 != count
        || file.sections.9.0 != count
    {
        return Err("unexpected original owner inventory identity/count".into());
    }
    println!(
        "{}",
        serde_json::json!({
            "verified_dto_inventory": true, "checkpoint_seq": anchor.physical_seq(),
            "decision_hash": anchor.chain().head().to_hex(), "engine": file.sections.1,
            "kernel_cut_us": file.sections.3.0, "seconds": started.elapsed().as_secs_f64(),
            "operational_writes": 0,
        })
    );
    Ok(())
}
