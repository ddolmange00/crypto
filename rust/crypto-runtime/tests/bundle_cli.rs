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
