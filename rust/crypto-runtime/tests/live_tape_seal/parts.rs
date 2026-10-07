//! Existing P3 lifecycle publishes several bounded certificates without a second worker owner.
use super::*;

#[tokio::test]
async fn same_p3_worker_advances_closed_parts_only_after_native_completion_and_queue_admission()
-> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = SealedTapeLimits {
        max_catalog_bytes: 64 * 1024,
        max_catalog_hours: 24,
        max_sources_per_hour: 16,
        max_rows_per_hour: 2,
        max_source_bytes_per_hour: 8192,
        max_parquet_bytes_per_hour: 1 << 20,
        max_record_bytes: 64 * 1024,
        read_batch_rows: 1,
    };
    let mut configured = options();
    configured.policy.max_segment_bytes = 8192;
    let mut writer = TapeWriter::open_with_sealed(&active, &sealed, configured, bounds.clone())?;
    let block = TapePolicy::default().ingest_sequence_block_size;
    for index in 0..5 {
        assert_eq!(
            writer.allocate_ingest_sequence(index * block, Ts(H12 + index as i64))?,
            index * block
        );
    }
    writer.allocate_ingest_sequence(5 * block, Ts(H13))?;
    let original = (
        writer.prefix()?,
        writer.next_seq(),
        writer.reserved_ingest_end()?,
    );
    let (watermark, watermark_rx) = watch::channel(Watermark::W0);
    let (stop, stop_rx) = watch::channel(false);
    let pressure = P0Pressure::default();
    let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, pressure.clone());
    let now = Ts(H13 + TAPE_SEAL_GRACE.0);
    let mut after = None;
    for index in 0..3 {
        assert!(supervisor.can_dispatch());
        let owned = owned_budget();
        let job = writer
            .plan_next_closed_part_seal(
                &sealed,
                now,
                &bounds,
                &TapeSealBudget {
                    zone: &owned.zone,
                    preflight: &owned.preflight,
                    free_space: owned.free_space.as_ref(),
                },
            )?
            .ok_or("original next closed part")?;
        assert!(
            writer
                .plan_next_closed_part_seal(
                    &sealed,
                    now,
                    &bounds,
                    &TapeSealBudget {
                        zone: &owned.zone,
                        preflight: &owned.preflight,
                        free_space: owned.free_space.as_ref(),
                    }
                )?
                .is_none(),
            "one original writer token"
        );
        supervisor.dispatch(job, owned, Arc::new(UninterruptedTapeSeal))?;
        let completion = match take_ready(&mut supervisor).await? {
            SealWorkerEvent::Completion(completion) => completion,
            SealWorkerEvent::Terminated(reason) => {
                return Err(format!("unexpected part worker termination: {reason:?}").into());
            }
        };
        let io = completion.io()?.ok_or("native part I/O")?;
        let part = writer.complete_part_seal(*completion)?;
        if let Some(after) = after {
            assert_eq!(part.certificate.prefix_before, after);
        }
        after = Some(part.certificate.prefix_after);
        assert_eq!(part.hour_complete, index == 2);
        assert_eq!(part.certificate.rows, if index == 2 { 1 } else { 2 });
        let source_bytes: u64 = part.certificate.sources.iter().map(|s| s.bytes).sum();
        assert_eq!(io.source_read_bytes, source_bytes * 4);
        assert!(part.path(&sealed)?.is_file());
        assert_eq!(
            (
                writer.prefix()?,
                writer.next_seq(),
                writer.reserved_ingest_end()?
            ),
            original
        );
        pressure.observe_backlog(1);
        assert!(
            !supervisor.can_dispatch(),
            "each successive part keeps P0 admission"
        );
        pressure.observe_backlog(0);
    }
    assert!(writer.next_closed_unsealed_hour(now)?.is_none());
    assert_eq!(supervisor.status().dispatches, 3);
    assert!(supervisor.drain().await.is_none());
    writer.close()?;
    let mut configured = options();
    configured.policy.max_segment_bytes = 8192;
    let cold = TapeWriter::open_with_sealed(&active, &sealed, configured, bounds)?;
    assert_eq!(
        (cold.prefix()?, cold.next_seq(), cold.reserved_ingest_end()?),
        original
    );
    assert_eq!(
        cold.with_locked_reader(|reader| reader.records().collect::<Result<Vec<_>, _>>())??
            .len(),
        6
    );
    drop((watermark, stop));
    Ok(())
}
