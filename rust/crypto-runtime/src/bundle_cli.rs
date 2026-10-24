//! Full bundle IO assembly. Compiles/validates declarations; never activates a strategy or kernel.
use crate::recipe_cli::{
    PackageOutcome, PackageStatus, RecipeCliError, compile_dir, find_package_dirs, read_optional,
};
use crate::replay::kernel_run::KERNEL_ENGINE_VERSION;
use crypto_domain::strategy::AvailablePrimitives;
use crypto_scenario::bundle::{
    BundleCatalog, BundleManifest, CompiledBundle, compile_bundle, load_frozen_bundle,
};
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

pub const BUNDLE_SOURCE: &str = "bundle.toml";
pub const BUNDLE_FROZEN: &str = "bundle.spkir.json";
pub const BUNDLE_MANIFEST: &str = "bundle_manifest.json";

fn io(path: &Path, source: std::io::Error) -> RecipeCliError {
    RecipeCliError::Io {
        path: path.display().to_string(),
        source,
    }
}
fn refused(path: &Path, reason: impl ToString) -> RecipeCliError {
    RecipeCliError::Refused {
        dir: path.display().to_string(),
        reason: reason.to_string(),
    }
}

pub fn find_bundle_dirs(root: &Path) -> Result<Vec<PathBuf>, RecipeCliError> {
    find_bundle_dirs_bounded(root, usize::MAX)
}

fn find_bundle_dirs_bounded(
    root: &Path,
    max_versions: usize,
) -> Result<Vec<PathBuf>, RecipeCliError> {
    let packages = root.join("packages");
    let mut dirs = Vec::new();
    for item in std::fs::read_dir(&packages).map_err(|e| io(&packages, e))? {
        let id = item.map_err(|e| io(&packages, e))?.path();
        if !id.is_dir() {
            continue;
        }
        for item in std::fs::read_dir(&id).map_err(|e| io(&id, e))? {
            let version = item.map_err(|e| io(&id, e))?.path();
            if [BUNDLE_SOURCE, BUNDLE_FROZEN, BUNDLE_MANIFEST]
                .iter()
                .any(|name| version.join(name).is_file())
            {
                dirs.push(version);
                if dirs.len() > max_versions {
                    return Err(refused(root, "package-version read budget exceeded"));
                }
            }
        }
    }
    dirs.sort();
    if dirs.is_empty() {
        return Err(RecipeCliError::NoPackages {
            root: root.display().to_string(),
        });
    }
    Ok(dirs)
}

fn load_dependencies(root: &Path) -> Result<RecipeCatalog, RecipeCliError> {
    let mut catalog = RecipeCatalog::default();
    for dir in find_package_dirs(root)? {
        let compiled = compile_dir(&dir)?.map_err(|reason| refused(&dir, reason))?;
        catalog
            .insert(compiled)
            .map_err(|error| refused(&dir, error))?;
    }
    Ok(catalog)
}

fn archive_primitives(engine: &str) -> Option<AvailablePrimitives> {
    (engine == KERNEL_ENGINE_VERSION
        || matches!(
            engine,
            "crypto-runtime.kernel.v9"
                | "crypto-runtime.kernel.v10"
                | "crypto-runtime.kernel.v11"
                | "crypto-runtime.kernel.v12"
                | "crypto-runtime.kernel.v13"
                | "crypto-runtime.kernel.v14"
                | "crypto-runtime.kernel.v15"
                | "crypto-runtime.kernel.v16"
                | "crypto-runtime.kernel.v17"
                | "crypto-runtime.kernel.v18"
                | "crypto-runtime.kernel.v19"
                | "crypto-runtime.kernel.v20"
                | "crypto-runtime.kernel.v21"
                | "crypto-runtime.kernel.v22"
                | "crypto-runtime.kernel.v23"
                | "crypto-runtime.kernel.v24"
                | "crypto-runtime.kernel.v25"
                | "crypto-runtime.kernel.v26"
                | "crypto-runtime.kernel.v27"
                | "crypto-runtime.kernel.v28"
                | "crypto-runtime.kernel.v29"
                | "crypto-runtime.kernel.v30"
                | "crypto-runtime.kernel.v31"
                | "crypto-runtime.kernel.v32"
                | "crypto-runtime.kernel.v33"
                | "crypto-runtime.kernel.v34"
                | "crypto-runtime.kernel.v35"
                | "crypto-runtime.kernel.v36"
                | "crypto-runtime.kernel.v37"
                | "crypto-runtime.kernel.v38"
                | "crypto-runtime.kernel.v39"
                | "crypto-runtime.kernel.v40"
                | "crypto-runtime.kernel.v41"
                | "crypto-runtime.kernel.v42"
                | "crypto-runtime.kernel.v43"
                | "crypto-runtime.kernel.v44"
                | "crypto-runtime.kernel.v45"
                | "crypto-runtime.kernel.v46"
                | "crypto-runtime.kernel.v47"
                | "crypto-runtime.kernel.v48"
                | "crypto-runtime.kernel.v49"
                | "crypto-runtime.kernel.v50"
                | "crypto-runtime.kernel.v51"
                | "crypto-runtime.kernel.v52"
                | "crypto-runtime.kernel.v53"
                | "crypto-runtime.kernel.v54"
                | "crypto-runtime.kernel.v55"
                | "crypto-runtime.kernel.v56"
                | "crypto-runtime.kernel.v57"
                | "crypto-runtime.kernel.v58"
                | "crypto-runtime.kernel.v59"
                | "crypto-runtime.kernel.v60"
                | "crypto-runtime.kernel.v61"
                | "crypto-runtime.kernel.v62"
                | "crypto-runtime.kernel.v63"
        ))
    .then(|| AvailablePrimitives::v3_initial(engine))
}

fn compile_sources(root: &Path) -> Result<Vec<(PathBuf, CompiledBundle)>, RecipeCliError> {
    let recipes = load_dependencies(root)?;
    let mut bundles = Vec::new();
    for dir in find_bundle_dirs(root)? {
        let path = dir.join(BUNDLE_SOURCE);
        let text = std::fs::read_to_string(&path).map_err(|e| io(&path, e))?;
        let source: toml::Table = text.parse().map_err(|e| refused(&path, e))?;
        let engines = source
            .get("compatibility")
            .and_then(|v| v.get("engine_versions"))
            .and_then(toml::Value::as_array)
            .ok_or_else(|| refused(&path, "missing engine compatibility"))?;
        let engine = engines
            .iter()
            .filter_map(toml::Value::as_str)
            .find(|engine| *engine == KERNEL_ENGINE_VERSION)
            .or_else(|| {
                engines
                    .iter()
                    .filter_map(toml::Value::as_str)
                    .find(|e| archive_primitives(e).is_some())
            })
            .ok_or_else(|| refused(&path, "unsupported package engine"))?;
        let available = archive_primitives(engine)
            .ok_or_else(|| refused(&path, "unsupported package engine"))?;
        let bundle = compile_bundle(
            &text,
            &recipes,
            &available,
            &CampaignCommonBounds::INITIAL,
            &ScenarioPolicy::for_engine(engine),
        )
        .map_err(|error| refused(&dir, error))?;
        let key = &bundle.manifest().key;
        if dir.file_name().and_then(|name| name.to_str()) != Some(key.version.as_str())
            || dir
                .parent()
                .and_then(Path::file_name)
                .and_then(|name| name.to_str())
                != Some(key.id.as_str())
        {
            return Err(refused(&dir, "directory identity differs from full bundle"));
        }
        bundles.push((dir, bundle));
    }
    Ok(bundles)
}

fn build_files(
    bundle: &CompiledBundle,
    dir: &Path,
) -> Result<[(&'static str, Vec<u8>); 2], RecipeCliError> {
    Ok([
        (BUNDLE_FROZEN, bundle.frozen().to_vec()),
        (
            BUNDLE_MANIFEST,
            bundle.manifest_bytes().map_err(|e| refused(dir, e))?,
        ),
    ])
}

/// Refuses changed existing artifacts before any write. Retry may finish identical partial output.
pub fn execute_bundle_compile(root: &Path) -> Result<Vec<PackageOutcome>, RecipeCliError> {
    let bundles = compile_sources(root)?;
    let mut prepared = Vec::new();
    for (dir, bundle) in &bundles {
        let files = build_files(bundle, dir)?;
        for (name, bytes) in &files {
            if let Some(old) = read_optional(&dir.join(name))?
                && old != *bytes
            {
                return Err(refused(
                    dir,
                    "immutable bundle artifacts differ; publish a new version",
                ));
            }
        }
        prepared.push(files);
    }
    let mut outcomes = Vec::new();
    for ((dir, bundle), files) in bundles.into_iter().zip(prepared) {
        let mut changed = false;
        for (name, bytes) in files {
            let path = dir.join(name);
            match std::fs::File::options()
                .write(true)
                .create_new(true)
                .open(&path)
            {
                Ok(mut file) => {
                    file.write_all(&bytes).map_err(|e| io(&path, e))?;
                    file.sync_all().map_err(|e| io(&path, e))?;
                    changed = true;
                }
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                    if read_optional(&path)?.as_deref() != Some(bytes.as_slice()) {
                        return Err(refused(&path, "concurrent writer changed immutable output"));
                    }
                }
                Err(error) => return Err(io(&path, error)),
            }
        }
        outcomes.push(PackageOutcome {
            dir,
            fingerprint: Some(bundle.manifest().content_hash.to_hex()),
            status: if changed {
                PackageStatus::Written
            } else {
                PackageStatus::Unchanged
            },
        });
    }
    Ok(outcomes)
}

pub fn execute_bundle_verify(root: &Path) -> Result<Vec<PackageOutcome>, RecipeCliError> {
    compile_sources(root)?
        .into_iter()
        .map(|(dir, bundle)| {
            let mut differing = Vec::new();
            for (name, bytes) in build_files(&bundle, &dir)? {
                if read_optional(&dir.join(name))?.as_deref() != Some(bytes.as_slice()) {
                    differing.push(name);
                }
            }
            Ok(PackageOutcome {
                dir,
                fingerprint: Some(bundle.manifest().content_hash.to_hex()),
                status: if differing.is_empty() {
                    PackageStatus::Match
                } else {
                    PackageStatus::Mismatch { files: differing }
                },
            })
        })
        .collect()
}

/// Load only verified sealed IRs, with complete bodies. Activation/generation belongs to I41.
pub fn load_bundle_catalog(root: &Path) -> Result<BundleCatalog, RecipeCliError> {
    load_bundle_catalog_bounded(root, usize::MAX, usize::MAX)
}

pub fn load_bundle_catalog_bounded(
    root: &Path,
    max_versions: usize,
    max_ir_bytes: usize,
) -> Result<BundleCatalog, RecipeCliError> {
    let mut catalog = BundleCatalog::default();
    let mut remaining = max_ir_bytes;
    for dir in find_bundle_dirs_bounded(root, max_versions)? {
        let path = dir.join(BUNDLE_FROZEN);
        let bytes = read_bounded(&path, remaining)?;
        remaining -= bytes.len();
        let header: crypto_scenario::bundle::compile::BundleIr =
            serde_json::from_slice(&bytes).map_err(|error| refused(&dir, error))?;
        let available = archive_primitives(&header.engine_version)
            .ok_or_else(|| refused(&dir, "unsupported archived package engine"))?;
        let loaded = load_frozen_bundle(
            &bytes,
            &available,
            &CampaignCommonBounds::INITIAL,
            &ScenarioPolicy::for_engine(&header.engine_version),
        )
        .map_err(|error| refused(&dir, error))?;
        let path = dir.join(BUNDLE_MANIFEST);
        let bytes = read_bounded(&path, max_ir_bytes)?;
        let mut manifest: BundleManifest =
            serde_json::from_slice(&bytes).map_err(|e| refused(&dir, e))?;
        manifest.source_hash = None; // TOML integrity is a development verify concern, not an IR dependency.
        if &manifest != loaded.manifest() {
            return Err(refused(
                &dir,
                "bundle manifest does not pin the validated IR",
            ));
        }
        let key = &loaded.manifest().key;
        if dir.file_name().and_then(|name| name.to_str()) != Some(key.version.as_str())
            || dir
                .parent()
                .and_then(Path::file_name)
                .and_then(|name| name.to_str())
                != Some(key.id.as_str())
        {
            return Err(refused(&dir, "directory differs from immutable bundle key"));
        }
        catalog
            .insert(loaded)
            .map_err(|error| refused(&dir, error))?;
    }
    Ok(catalog)
}

pub(crate) fn read_bounded(path: &Path, limit: usize) -> Result<Vec<u8>, RecipeCliError> {
    let file = std::fs::File::open(path).map_err(|e| io(path, e))?;
    let length = u64::try_from(limit).unwrap_or(u64::MAX).saturating_add(1);
    let mut bytes = Vec::new();
    file.take(length)
        .read_to_end(&mut bytes)
        .map_err(|e| io(path, e))?;
    if bytes.len() > limit {
        return Err(refused(path, "package input byte budget exceeded"));
    }
    Ok(bytes)
}
