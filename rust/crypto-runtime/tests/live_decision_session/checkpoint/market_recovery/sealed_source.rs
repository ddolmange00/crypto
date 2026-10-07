//! Fixture-owned hourly copies feed the existing native recovery consumers.
use super::*;
use crypto_runtime::live::recorder::start::RESIDENT_SEALED_TAPE_LIMITS;
use crypto_store::tape::{SealedTapeLimits, SegmentId, TAPE_SEAL_GRACE, TapeSealBudget};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum TapeSource {
    Active,
    Retained,
    SealedOnly,
}

pub(crate) fn bounds() -> SealedTapeLimits {
    SealedTapeLimits {
        max_catalog_bytes: 1 << 20,
        max_source_bytes_per_hour: 1 << 20,
        max_parquet_bytes_per_hour: 1 << 20,
        ..RESIDENT_SEALED_TAPE_LIMITS
    }
}

pub(crate) fn open_sink(config: StoreSinkConfig, source: TapeSource) -> Fallible<StoreRollupSink> {
    Ok(match source {
        TapeSource::Active => {
            StoreRollupSink::open(config, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?
        }
        TapeSource::Retained | TapeSource::SealedOnly => {
            let sealed = config.lake_root.join("tape");
            StoreRollupSink::open_with_sealed(
                config,
                &RecorderPolicy::initial(),
                Box::new(PlentyOfSpace),
                &sealed,
                bounds(),
            )?
        }
    })
}

pub(crate) fn archive_closed_prefix(root: &Path, source: TapeSource) -> Fallible<()> {
    if source == TapeSource::Active {
        return Ok(());
    }
    let config = store_config(root);
    let sealed = config.lake_root.join("tape");
    let active = config.tape_root.clone();
    let original = TapeReader::open(&active)?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    let zone = config.tape.zone.clone();
    let preflight = config.preflight;
    let mut writer = TapeWriter::open_with_sealed(&active, &sealed, config.tape, bounds())?;
    let original_prefix = writer.prefix()?;
    let original_next = writer.next_seq();
    let original_reservation = writer.reserved_ingest_end()?;
    let hour = SegmentId::hour_of(Ts(SYNTH_START));
    let next_hour = SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0 + Dur::HOUR.0;
    let certificate = writer.seal_closed_hour(
        &sealed,
        hour,
        Ts(next_hour + TAPE_SEAL_GRACE.0),
        &bounds(),
        &TapeSealBudget {
            zone: &zone,
            preflight: &preflight,
            free_space: &PlentyOfSpace,
        },
    )?;
    assert_eq!(writer.prefix()?, original_prefix);
    assert_eq!(writer.next_seq(), original_next);
    assert_eq!(writer.reserved_ingest_end()?, original_reservation);
    writer.close()?;
    if source == TapeSource::SealedOnly {
        let retained = root.join("retained-original-tape");
        std::fs::create_dir_all(&retained)?;
        for original in &certificate.sources {
            let id = SegmentId {
                seg: original.segment,
                ..hour
            };
            let path = id.path(&active)?;
            std::fs::rename(path, retained.join(id.file_name()))?;
        }
    }
    let sink = open_sink(store_config(root), source)?;
    assert_eq!(sink.tape_writer().prefix()?, original_prefix);
    assert_eq!(sink.tape_writer().next_seq(), original_next);
    assert_eq!(
        sink.tape_writer().reserved_ingest_end()?,
        original_reservation
    );
    sink.tape_writer().with_locked_reader(|reader| {
        assert_eq!(reader.records().collect::<Result<Vec<_>, _>>()?, original);
        Ok::<_, crypto_store::tape::TapeError>(())
    })??;
    Ok(())
}
