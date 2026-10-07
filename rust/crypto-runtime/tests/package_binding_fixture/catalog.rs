//! Registry fixtures keep the current bodies and the original archive under the same byte cap.
use crypto_runtime::bundle_cli::load_bundle_catalog;
use crypto_scenario::bundle::BundleCatalog;
use std::path::Path;

pub fn load_catalog() -> Result<BundleCatalog, Box<dyn std::error::Error>> {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    let archived = load_bundle_catalog(&root.join("strategies"))?;
    let mut selected = BundleCatalog::default();
    for (key, bundle) in archived.iter() {
        if matches!(key.id.as_str(), "REFERENCE_A" | "REFERENCE_B")
            && (key.version == "0.1.0"
                || bundle.ir().engine_version
                    == crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION)
        {
            selected.insert(bundle.clone())?;
        }
    }
    Ok(selected)
}
