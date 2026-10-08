//! Recheck current physical zone bytes before each resident artifact publication.
use std::path::Path;

use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::retention::{FreeSpaceProbe, StoragePolicy, compute_required_free_bytes};

use crate::live::error::LiveError;

pub(super) fn validate_publication(
    storage: &StoragePolicy,
    architecture: &Path,
    root: &Path,
    planned: u64,
    probe: &dyn FreeSpaceProbe,
) -> Result<(), LiveError> {
    let (used, cap) = read_zone_usage(storage, architecture, root)?;
    if planned == 0 || used.checked_add(planned).is_none_or(|bytes| bytes > cap) {
        return Err(LiveError::frame(format!(
            "resident checkpoint budget: publication exceeds physical zone peak used_bytes={used} planned_bytes={planned} cap_bytes={cap}"
        )));
    }
    validate_free_space(storage, root, planned, probe)
}

/// The configured maximum is a ceiling, not an estimate of this checkpoint's size. Give the
/// existing bounded streaming encoder the smaller remaining zone allowance; its HashWriter
/// checks every write before touching the staging file. Hard-link publication adds no second
/// physical copy. Originals and abandoned staging remain counted; no future deletion is assumed.
pub(super) fn bound_publication(
    storage: &StoragePolicy,
    architecture: &Path,
    root: &Path,
    mut limits: CheckpointLimits,
    probe: &dyn FreeSpaceProbe,
) -> Result<CheckpointLimits, LiveError> {
    let (used, cap) = read_zone_usage(storage, architecture, root)?;
    let remaining = cap.saturating_sub(used);
    if remaining == 0 {
        return Err(LiveError::frame(format!(
            "resident checkpoint budget: no physical zone allowance used_bytes={used} cap_bytes={cap}"
        )));
    }
    limits.max_file_bytes = limits.max_file_bytes.min(remaining);
    limits.max_frame_bytes = limits.max_frame_bytes.min(limits.max_file_bytes);
    limits
        .validate()
        .map_err(|error| LiveError::frame(format!("resident checkpoint budget: {error}")))?;
    validate_free_space(storage, root, limits.max_file_bytes, probe)?;
    Ok(limits)
}

fn read_zone_usage(
    storage: &StoragePolicy,
    architecture: &Path,
    root: &Path,
) -> Result<(u64, u64), LiveError> {
    let fail = |error: String| LiveError::frame(format!("resident checkpoint budget: {error}"));
    let plan = crate::maintain::build_policy_plan(storage, architecture, root)
        .map_err(|error| fail(error.to_string()))?;
    if !plan.is_clean() {
        return Err(fail("storage plan is not clean".into()));
    }
    let row =
        crate::archive::find_policy_store(storage, "b").map_err(|error| fail(error.to_string()))?;
    let zone_id = row
        .zone
        .as_ref()
        .ok_or_else(|| fail("checkpoint zone missing".into()))?;
    let zone = plan
        .zones
        .iter()
        .find(|zone| &zone.id == zone_id)
        .ok_or_else(|| fail("checkpoint zone is not measured".into()))?;
    if zone.partial {
        return Err(fail(format!(
            "checkpoint zone is partially measured zone={} measured_bytes={} cap_bytes={}",
            zone.id, zone.used, zone.cap
        )));
    }
    Ok((zone.used, zone.cap))
}

fn validate_free_space(
    storage: &StoragePolicy,
    root: &Path,
    planned: u64,
    probe: &dyn FreeSpaceProbe,
) -> Result<(), LiveError> {
    let fail = |error: String| LiveError::frame(format!("resident checkpoint budget: {error}"));
    let required = compute_required_free_bytes(&storage.preflight, planned)
        .map_err(|error| fail(error.to_string()))?;
    let available = probe
        .read_available_bytes(root)
        .map_err(|error| fail(error.to_string()))?;
    if available < required {
        return Err(fail(format!(
            "publication free-space preflight failed available_bytes={available} required_bytes={required} planned_bytes={planned}"
        )));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_store::checkpoint::{CheckpointError, read_checkpoint, write_checkpoint};
    use crypto_store::retention::load_storage_policy;

    struct Available(u64);
    impl FreeSpaceProbe for Available {
        fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
            Ok(self.0)
        }
    }

    #[test]
    fn original_and_abandoned_files_count_before_a_new_checkpoint()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .parent()
            .unwrap();
        let mut storage = load_storage_policy(&repo.join("config/v3/storage_policy.toml"))?;
        let zone_id = crate::archive::find_policy_store(&storage, "b")?
            .zone
            .clone()
            .unwrap();
        let zone = storage
            .zones
            .iter_mut()
            .find(|zone| zone.id == zone_id)
            .unwrap();
        storage.budget_total.0 -= zone.cap.0;
        zone.cap.0 = 12_288;
        storage.budget_total.0 += zone.cap.0;
        let checkpoint = root.path().join("data/runtime_v3/checkpoints");
        std::fs::create_dir_all(checkpoint.join("original"))?;
        let first = checkpoint.join("original/seed.cpipc");
        let second = checkpoint.join("original/aux.cpipc");
        std::fs::write(&first, vec![1u8; 4096])?;
        std::fs::write(&second, vec![2u8; 4096])?;
        let architecture = repo.join("ARCHITECTURE.md");
        validate_publication(
            &storage,
            &architecture,
            root.path(),
            4096,
            &Available(u64::MAX),
        )?;
        assert!(
            validate_publication(
                &storage,
                &architecture,
                root.path(),
                8192,
                &Available(u64::MAX)
            )
            .is_err(),
            "boot must reserve its third full artifact"
        );
        // Resident publication has a byte ceiling, not a requirement to allocate the maximum.
        // Actual encoder writes stay bounded even when the configured maximum cannot fit.
        let codec = CheckpointLimits {
            max_file_bytes: 1 << 20,
            max_frame_bytes: 4096,
            max_frame_uncompressed_bytes: 1 << 20,
            max_tokens: 100_000,
            max_text_bytes: 1 << 20,
            max_scalar_bytes: 128,
            max_depth: 64,
            frame_rows: 64,
            frame_text_bytes: 128,
        };
        let bounded = bound_publication(
            &storage,
            &architecture,
            root.path(),
            codec,
            &Available(u64::MAX),
        )?;
        assert_eq!(bounded.max_file_bytes, 4096);
        let directory = "data/runtime_v3/checkpoints";
        let too_large: Vec<u64> = (0..1000).collect();
        assert!(matches!(
            write_checkpoint(root.path(), directory, &too_large, bounded),
            Err(CheckpointError::Limit("file bytes"))
        ));
        assert_eq!(
            std::fs::read_dir(&checkpoint)?.count(),
            1,
            "failed staging is not published"
        );
        let small = vec![1u64, 2, 3];
        let pointer = write_checkpoint(root.path(), directory, &small, bounded)?;
        assert!(8192 + pointer.bytes <= 12_288);
        assert_eq!(
            read_checkpoint::<Vec<u64>>(root.path(), &pointer, codec)?,
            small
        );
        assert!(
            bound_publication(&storage, &architecture, root.path(), codec, &Available(0)).is_err()
        );
        assert!(
            validate_publication(&storage, &architecture, root.path(), 4096, &Available(0))
                .is_err()
        );
        let abandoned = checkpoint.join(".checkpoint-abandoned.partial");
        std::fs::write(&abandoned, vec![3u8; 1])?;
        assert!(
            validate_publication(
                &storage,
                &architecture,
                root.path(),
                4096,
                &Available(u64::MAX)
            )
            .is_err()
        );
        assert_eq!(std::fs::metadata(first)?.len(), 4096);
        assert_eq!(std::fs::metadata(second)?.len(), 4096);
        assert_eq!(std::fs::metadata(abandoned)?.len(), 1);
        Ok(())
    }
}
