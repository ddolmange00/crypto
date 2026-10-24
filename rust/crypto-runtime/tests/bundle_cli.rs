//! Full bundle IO with tiny owned fixtures; never opens operational market/holdout/position stores.
use crypto_domain::strategy::PackageKey;
use crypto_runtime::bundle_cli::{
    BUNDLE_FROZEN, BUNDLE_MANIFEST, execute_bundle_compile, execute_bundle_verify,
    load_bundle_catalog,
};
use crypto_runtime::recipe_cli::{PackageStatus, load_recipe_catalog};
use std::path::Path;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
fn fixture(root: &Path) -> Fallible<()> {
    let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    for id in ["A", "B", "REFERENCE_A", "REFERENCE_B"] {
        let (version, name) = if id.starts_with("REFERENCE_") {
            ("0.1.0", "bundle.toml")
        } else {
            ("1.0.0", "strategy.toml")
        };
        let dir = root.join("packages").join(id).join(version);
        std::fs::create_dir_all(&dir)?;
        std::fs::copy(
            repo.join("strategies/packages")
                .join(id)
                .join(version)
                .join(name),
            dir.join(name),
        )?;
    }
    Ok(())
}

#[test]
fn compile_verify_load_preserve_full_bodies_and_compiled_ir_needs_no_recipe_source() -> Fallible<()>
{
    let dir = tempfile::Builder::new()
        .prefix("crypto_i40_bundle_")
        .tempdir()?;
    fixture(dir.path())?;
    assert!(
        execute_bundle_compile(dir.path())?
            .iter()
            .all(|r| r.status == PackageStatus::Written)
    );
    assert!(
        execute_bundle_compile(dir.path())?
            .iter()
            .all(|r| r.status == PackageStatus::Unchanged)
    );
    assert!(
        execute_bundle_verify(dir.path())?
            .iter()
            .all(|r| r.status == PackageStatus::Match)
    );
    let bundles = load_bundle_catalog(dir.path())?;
    assert_eq!(bundles.len(), 2);
    let key = PackageKey {
        id: "REFERENCE_A".to_string(),
        version: "0.1.0".to_string(),
    };
    let body = bundles.fetch(&key).ok_or("bundle")?;
    assert!(
        !body.ir().recipes["A"]
            .package
            .management
            .hard_invalidations
            .is_empty()
    );
    assert!(
        !body.ir().recipes["A"]
            .package
            .management
            .build_zones
            .is_empty()
    );
    assert_eq!(body.ir().entry.len(), 3);
    assert_eq!(
        load_recipe_catalog(dir.path())?.0.len(),
        3,
        "legacy path excludes full bundle sources"
    );
    // Remove only files made in this test's owned TempDir. Sealed bundles are self-contained.
    std::fs::remove_file(dir.path().join("packages/A/1.0.0/strategy.toml"))?;
    std::fs::remove_file(dir.path().join("packages/B/1.0.0/strategy.toml"))?;
    std::fs::remove_file(dir.path().join("packages/REFERENCE_A/0.1.0/bundle.toml"))?;
    assert_eq!(
        load_bundle_catalog(dir.path())?
            .fetch(&key)
            .ok_or("self-contained bundle")?
            .ir(),
        body.ir()
    );
    Ok(())
}

#[test]
fn changing_an_existing_version_cannot_overwrite_its_published_ir_or_manifest() -> Fallible<()> {
    let dir = tempfile::Builder::new()
        .prefix("crypto_i40_immutable_")
        .tempdir()?;
    fixture(dir.path())?;
    execute_bundle_compile(dir.path())?;
    let bundle = dir.path().join("packages/REFERENCE_A/0.1.0");
    let frozen = std::fs::read(bundle.join(BUNDLE_FROZEN))?;
    let manifest = std::fs::read(bundle.join(BUNDLE_MANIFEST))?;
    let source = bundle.join("bundle.toml");
    let text = std::fs::read_to_string(&source)?;
    std::fs::write(
        &source,
        text.replace("max_ttl_bars = 24", "max_ttl_bars = 23"),
    )?;
    assert!(execute_bundle_compile(dir.path()).is_err());
    assert!(
        execute_bundle_verify(dir.path())?
            .iter()
            .any(|r| matches!(r.status, PackageStatus::Mismatch { .. }))
    );
    assert_eq!(std::fs::read(bundle.join(BUNDLE_FROZEN))?, frozen);
    assert_eq!(std::fs::read(bundle.join(BUNDLE_MANIFEST))?, manifest);
    // Admission reads published IR, never silently adopts an editable TOML.
    assert_eq!(load_bundle_catalog(dir.path())?.len(), 2);
    std::fs::write(bundle.join(BUNDLE_FROZEN), b"{}")?;
    assert!(
        load_bundle_catalog(dir.path()).is_err(),
        "invalid published IR has no fallback"
    );
    Ok(())
}

#[test]
fn a_failed_dependency_or_directory_identity_creates_no_output() -> Fallible<()> {
    let dir = tempfile::Builder::new()
        .prefix("crypto_i40_refuse_")
        .tempdir()?;
    fixture(dir.path())?;
    let recipe = dir.path().join("packages/A/1.0.0/strategy.toml");
    let original = std::fs::read_to_string(&recipe)?;
    std::fs::write(
        &recipe,
        original.replace("width_a = \"0.5\"", "width_a = \"0.4\""),
    )?;
    assert!(execute_bundle_compile(dir.path()).is_err());
    for id in ["REFERENCE_A", "REFERENCE_B"] {
        assert!(
            !dir.path()
                .join("packages")
                .join(id)
                .join("0.1.0")
                .join(BUNDLE_FROZEN)
                .exists()
        );
    }
    std::fs::write(&recipe, original)?;
    let source = dir.path().join("packages/REFERENCE_A/0.1.0/bundle.toml");
    let text = std::fs::read_to_string(&source)?;
    std::fs::write(
        &source,
        text.replace("id = \"REFERENCE_A\"", "id = \"WRONG_PATH\""),
    )?;
    assert!(execute_bundle_compile(dir.path()).is_err());
    Ok(())
}

/// D-89 regression: `ScenarioLimits` gained the optional `max_ttl_hours` and `max_ttl_bars` became
/// optional; every committed bundle (MAJOR_* 1.0.16 and SHORT_* 1.0.3 included) still recompiles to
/// its committed IR and manifest bytes, so content and IR hashes are unchanged — the v63 bodies
/// under the archived kernel.v63 primitives and `ScenarioPolicy::before_v64` (D-93). The engine
/// v64 bodies (MAJOR_* 1.0.17, SHORT_* 1.0.4 with `max_ttl_hours = 12`, IND_PULLBACK 1.0.2,
/// REFERENCE_* 0.55.0) verify too. Read-only over the repository `strategies/` tree.
#[test]
fn d89_committed_bundles_keep_ir_and_manifest_bytes() -> Fallible<()> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../strategies");
    let outcomes = execute_bundle_verify(&root)?;
    let mismatched: Vec<_> = outcomes
        .iter()
        .filter(|r| r.status != PackageStatus::Match)
        .map(|r| r.dir.display().to_string())
        .collect();
    assert!(mismatched.is_empty(), "{mismatched:?}");
    for (id, version) in [
        ("MAJOR_REJECTION", "1.0.16"),
        ("MAJOR_ACCEPTANCE", "1.0.16"),
        ("SHORT_REJECTION", "1.0.3"),
        ("SHORT_ACCEPTANCE", "1.0.3"),
        ("IND_PULLBACK", "1.0.1"),
        ("MAJOR_REJECTION", "1.0.17"),
        ("MAJOR_ACCEPTANCE", "1.0.17"),
        ("SHORT_REJECTION", "1.0.4"),
        ("SHORT_ACCEPTANCE", "1.0.4"),
        ("IND_PULLBACK", "1.0.2"),
        ("REFERENCE_A", "0.55.0"),
        ("REFERENCE_B", "0.55.0"),
    ] {
        assert!(
            outcomes
                .iter()
                .any(|r| r.dir.ends_with(Path::new(id).join(version))),
            "{id} {version} verified"
        );
    }
    let catalog = load_bundle_catalog(&root)?;
    let read = |id: &str, version: &str| {
        catalog
            .fetch(&PackageKey {
                id: id.into(),
                version: version.into(),
            })
            .ok_or_else(|| format!("{id} {version} loaded"))
    };
    for (id, old, new) in [
        ("MAJOR_REJECTION", "1.0.16", "1.0.17"),
        ("SHORT_REJECTION", "1.0.3", "1.0.4"),
        ("SHORT_ACCEPTANCE", "1.0.3", "1.0.4"),
        ("IND_PULLBACK", "1.0.1", "1.0.2"),
        ("REFERENCE_A", "0.54.0", "0.55.0"),
    ] {
        let (old, new) = (read(id, old)?.ir(), read(id, new)?.ir());
        assert_eq!(old.engine_version, "crypto-runtime.kernel.v63", "{id}");
        assert_eq!(new.engine_version, "crypto-runtime.kernel.v64", "{id}");
        // The v64 common policy (D-88 · D-90 · D-92 · D-94) hashes differently.
        assert_ne!(old.common_policy_hash, new.common_policy_hash, "{id}");
        let (old, new) = (
            &old.declaration.scenario.limits,
            &new.declaration.scenario.limits,
        );
        if id.starts_with("SHORT_") {
            assert_eq!(
                (old.max_ttl_bars, old.max_ttl_hours),
                (Some(12), None),
                "{id}"
            );
            assert_eq!(
                (new.max_ttl_bars, new.max_ttl_hours),
                (None, Some(12)),
                "{id}"
            );
        } else {
            assert_eq!(
                (new.max_ttl_bars, new.max_ttl_hours),
                (old.max_ttl_bars, old.max_ttl_hours),
                "{id}"
            );
        }
    }
    Ok(())
}
