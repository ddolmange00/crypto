//! Recheck current physical zone bytes before each resident artifact publication.
use std::path::Path;

use crypto_store::retention::{FreeSpaceProbe, StoragePolicy, compute_required_free_bytes};

use crate::live::error::LiveError;

pub(super) fn validate_publication(
    storage: &StoragePolicy,
    architecture: &Path,
    root: &Path,
    planned: u64,
    probe: &dyn FreeSpaceProbe,
) -> Result<(), LiveError> {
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
    // Keep originals, prior generations and abandoned staging in the measured peak.
    // Publication does not delete evidence or borrow space from future retention.
    if planned == 0
        || zone.partial
        || zone
            .used
            .checked_add(planned)
            .is_none_or(|bytes| bytes > zone.cap)
    {
        return Err(fail("publication exceeds physical zone peak".into()));
    }
    let required = compute_required_free_bytes(&storage.preflight, planned)
        .map_err(|error| fail(error.to_string()))?;
    let available = probe
        .read_available_bytes(root)
        .map_err(|error| fail(error.to_string()))?;
    if available < required {
        return Err(fail("publication free-space preflight failed".into()));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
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
