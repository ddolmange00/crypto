//! Genuine publication lag keeps the original tail outside PIT; original artifact stays fixed.
use super::*;
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Px, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, StepPayloads, build_envelope};
use crypto_store::ledger::{LedgerPolicy, LedgerReader};

#[test]
fn pit_seed_tail_capability_survives_exact_original_artifact_and_actual_late_intake() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let spec = fixture_spec(root.path())?;
    for symbol in CORE_SYMBOLS {
        let rows: Vec<_> = (0..60)
            .map(|minute| {
                row(
                    FROM + minute * MIN,
                    0,
                    FROM + (minute + 1) * MIN + 250_000,
                    100_000_000_000,
                )
            })
            .collect();
        ingest(root.path(), symbol, &rows, "original-publication-lag")?;
    }
    let mut original = ResidentSeed::load(&spec, starts())?;
    let original_books = CORE_SYMBOLS
        .into_iter()
        .map(|symbol| {
            assert_eq!(
                original.books[&symbol].latest_minute_close(),
                Some(Ts(CUT - MIN))
            );
            assert!(original.books[&symbol].read_seed_tail_reconstruction_ready(Ts(CUT)));
            Ok((
                symbol,
                original.books[&symbol].capture_snapshot_checked(Ts(CUT))?,
            ))
        })
        .collect::<Fallible<BTreeMap<_, _>>>()?;
    let pointer =
        original.publish_artifact(&spec, root.path(), "seed-tail-original", artifact_limits())?;
    let mut prepared = PreparedResident::prepare(&spec, original, policy(), None)?;
    let genesis = prepared.genesis().clone();
    let owner_limits = SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1 << 20,
    };
    let restored = ResidentSeed::read_artifact(
        &spec,
        root.path(),
        &pointer,
        &genesis,
        artifact_limits(),
        owner_limits,
    )?;
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            restored.books[&symbol].capture_snapshot_checked(Ts(CUT))?,
            original_books[&symbol]
        );
    }
    let mut reopened = PreparedResident::prepare(&spec, restored, policy(), Some(&genesis))?;
    assert_eq!(reopened.genesis(), &genesis);
    let path = root.path().join("shadow-ledger.sqlite3");
    let writer = kernel_fixture::open_ledger_writer(&path, genesis.run_key())?;
    drop(writer);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let mut first = prepared.create_fresh_kernel(&ledger)?;
    let mut cold = reopened.create_fresh_kernel(&ledger)?;
    assert!(first.read_seed_tail_reconstruction_ready());
    assert!(cold.read_seed_tail_reconstruction_ready());
    let held = first.capture_owned_history_snapshot(Ts(CUT))?;
    for saved in &held.symbols {
        let binding = genesis
            .sources()
            .iter()
            .find(|source| source.symbol == saved.symbol)
            .ok_or("original symbol binding")?;
        assert_eq!(saved.source_binding, binding.history);
    }
    let receipt = Ts(CUT + 2 * MIN);
    let mut events = Vec::new();
    let mut payloads = StepPayloads::new();
    for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
        let source = row(CUT - MIN, 0, CUT + 250_000, 100_000_000_000);
        let bar = Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol,
                origin: SeriesOrigin::Native,
            },
            tf: Tf::M1,
            open_time: Ts(source.open_time_us),
            open: Px(source.open_e8),
            high: Px(source.high_e8),
            low: Px(source.low_e8),
            close: Px(source.close_e8),
            volume: Vol(source.volume_e8),
            finalized: true,
            bar_source_revision: 0,
            late: true,
        })?;
        let payload = EventPayload::Bar(bar);
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(symbol),
                source_event_time: None,
                available_at: receipt,
                ingest_seq: Some(u64::try_from(index)? + 1),
                provenance: Provenance::ADirect,
            },
            &payload,
        )?;
        payloads.insert(envelope.event_id, payload);
        events.push(envelope);
    }
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: receipt,
        boundary: receipt,
        events,
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: receipt,
            present_mask: CORE_SYMBOLS.into_iter().collect(),
            closed_at: receipt,
        })?,
    })?;
    let expected = first.step(&batch, &payloads)?;
    assert_eq!(cold.step(&batch, &payloads)?, expected);
    assert!(expected.iter().all(|row| row.available_at == receipt));
    assert!(!expected.iter().any(|row| matches!(
        row.kind,
        K::EntryIntent | K::CapitalReserved | K::ShadowOrderCreated | K::CampaignOpened
    )));
    assert!(!first.read_seed_tail_reconstruction_ready());
    let admitted = first.capture_owned_history_snapshot(receipt)?;
    assert!(
        admitted
            .symbols
            .iter()
            .all(|saved| saved.seed_tail_consumed)
    );
    for saved in &admitted.symbols {
        assert_eq!(
            saved.source_binding,
            held.symbols
                .iter()
                .find(|old| old.symbol == saved.symbol)
                .ok_or("original owned source")?
                .source_binding
        );
    }
    assert_eq!(first.chain(), cold.chain());
    assert_eq!(first.state().build_summary(), cold.state().build_summary());
    // Genuine late intake never rewrites the pinned seed artifact or its PIT native owners.
    let unchanged = ResidentSeed::read_artifact(
        &spec,
        root.path(),
        &pointer,
        &genesis,
        artifact_limits(),
        owner_limits,
    )?;
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            unchanged.books[&symbol].capture_snapshot_checked(Ts(CUT))?,
            original_books[&symbol]
        );
    }
    Ok(())
}
