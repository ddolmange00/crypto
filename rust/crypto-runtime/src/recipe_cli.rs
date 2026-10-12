//! `crypto-runtime recipe compile|verify --root strategies` (PLAN I27 C50-08; ARCHITECTURE §9
//! `strategies/packages/<ID>/<VERSION>/strategy.toml → strategy.spkg.json + manifest.json`).
//!
//! The runtime does the IO; the kernel compiler (`crypto_scenario::recipe::compile_package`) gets
//! the TOML text and returns the frozen bytes and manifest.
//! - `compile` writes `strategy.spkg.json` (canonical JSON) and `manifest.json` (canonical JSON)
//!   next to every `strategy.toml`, without a trailing newline so an `autocrlf` checkout cannot
//!   alter them;
//! - `verify` recompiles and compares both files byte for byte.
//!
//! A package directory must be `<root>/packages/<id>/<version>/` with the id and version its TOML
//! declares. Outcomes are listed in path order.
use std::path::{Path, PathBuf};

use crypto_scenario::recipe::{CompiledPackage, compile_package};

pub const SOURCE_FILE: &str = "strategy.toml";
pub const FROZEN_FILE: &str = "strategy.spkg.json";
pub const MANIFEST_FILE: &str = "manifest.json";

#[derive(Debug, thiserror::Error)]
pub enum RecipeCliError {
    #[error("{path}: {source}")]
    Io {
        path: String,
        source: std::io::Error,
    },
    #[error("{root}: no package under packages/<id>/<version>/strategy.toml")]
    NoPackages { root: String },
    #[error("{dir}: package refused: {reason}")]
    Refused { dir: String, reason: String },
}

fn io_error(path: &Path) -> impl FnOnce(std::io::Error) -> RecipeCliError + '_ {
    move |source| RecipeCliError::Io {
        path: path.display().to_string(),
        source,
    }
}

/// Result for one package directory.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PackageStatus {
    /// `compile`: files written (content changed or new).
    Written,
    /// `compile`: files already held these bytes.
    Unchanged,
    /// `verify`: both files equal the recompiled bytes.
    Match,
    /// `verify`: these files differ from the recompiled bytes (or are missing).
    Mismatch { files: Vec<&'static str> },
    /// The package does not compile or sits in the wrong directory.
    Refused { reason: String },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PackageOutcome {
    pub dir: PathBuf,
    pub fingerprint: Option<String>,
    pub status: PackageStatus,
}

impl PackageOutcome {
    pub fn build_line(&self) -> String {
        let status = match &self.status {
            PackageStatus::Written => "written".to_string(),
            PackageStatus::Unchanged => "unchanged".to_string(),
            PackageStatus::Match => "match".to_string(),
            PackageStatus::Mismatch { files } => format!("mismatch files={}", files.join(",")),
            PackageStatus::Refused { reason } => format!("refused reason={reason:?}"),
        };
        format!(
            "package={} fingerprint={} status={status}",
            self.dir.display(),
            self.fingerprint.as_deref().unwrap_or("-")
        )
    }
}

/// `<root>/packages/*/*/strategy.toml` directories in path order.
pub fn find_package_dirs(root: &Path) -> Result<Vec<PathBuf>, RecipeCliError> {
    let packages = root.join("packages");
    let mut dirs = Vec::new();
    for id_entry in std::fs::read_dir(&packages).map_err(io_error(&packages))? {
        let id_dir = id_entry.map_err(io_error(&packages))?.path();
        if !id_dir.is_dir() {
            continue;
        }
        for version_entry in std::fs::read_dir(&id_dir).map_err(io_error(&id_dir))? {
            let version_dir = version_entry.map_err(io_error(&id_dir))?.path();
            if version_dir.join(SOURCE_FILE).is_file() {
                dirs.push(version_dir);
            }
        }
    }
    if dirs.is_empty() {
        return Err(RecipeCliError::NoPackages {
            root: root.display().to_string(),
        });
    }
    dirs.sort();
    Ok(dirs)
}

fn file_name(path: &Path) -> String {
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default()
}

/// Compiles the TOML of `dir` and checks the directory names; `Err` = refusal reason.
pub(crate) fn compile_dir(dir: &Path) -> Result<Result<CompiledPackage, String>, RecipeCliError> {
    let source = dir.join(SOURCE_FILE);
    let text = std::fs::read_to_string(&source).map_err(io_error(&source))?;
    let compiled = match compile_package(&text) {
        Ok(compiled) => compiled,
        Err(error) => return Ok(Err(error.to_string())),
    };
    let version_name = file_name(dir);
    let id_name = dir.parent().map(file_name).unwrap_or_default();
    if id_name != compiled.manifest.id.0 || version_name != compiled.manifest.version {
        return Ok(Err(format!(
            "directory {id_name}/{version_name} differs from package {}/{}",
            compiled.manifest.id.0, compiled.manifest.version
        )));
    }
    Ok(Ok(compiled))
}

fn build_files(compiled: &CompiledPackage) -> Result<[(&'static str, Vec<u8>); 2], String> {
    let manifest = compiled
        .manifest_bytes()
        .map_err(|error| error.to_string())?;
    Ok([
        (FROZEN_FILE, compiled.frozen.clone()),
        (MANIFEST_FILE, manifest),
    ])
}

pub(crate) fn read_optional(path: &Path) -> Result<Option<Vec<u8>>, RecipeCliError> {
    match std::fs::read(path) {
        Ok(bytes) => Ok(Some(bytes)),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(io_error(path)(error)),
    }
}

fn execute_package_dir(dir: &Path, write: bool) -> Result<PackageOutcome, RecipeCliError> {
    let refused = |reason: String, fingerprint: Option<String>| PackageOutcome {
        dir: dir.to_path_buf(),
        fingerprint,
        status: PackageStatus::Refused { reason },
    };
    let compiled = match compile_dir(dir)? {
        Ok(compiled) => compiled,
        Err(reason) => return Ok(refused(reason, None)),
    };
    let fingerprint = Some(compiled.manifest.fingerprint.to_hex());
    let files = match build_files(&compiled) {
        Ok(files) => files,
        Err(reason) => return Ok(refused(reason, fingerprint)),
    };
    let mut differing = Vec::new();
    for (name, bytes) in &files {
        let path = dir.join(name);
        if read_optional(&path)?.as_deref() != Some(bytes.as_slice()) {
            differing.push(*name);
            if write {
                std::fs::write(&path, bytes).map_err(io_error(&path))?;
            }
        }
    }
    let status = match (write, differing.is_empty()) {
        (true, true) => PackageStatus::Unchanged,
        (true, false) => PackageStatus::Written,
        (false, true) => PackageStatus::Match,
        (false, false) => PackageStatus::Mismatch { files: differing },
    };
    Ok(PackageOutcome {
        dir: dir.to_path_buf(),
        fingerprint,
        status,
    })
}

/// `recipe compile`: every package under `root`.
pub fn execute_recipe_compile(root: &Path) -> Result<Vec<PackageOutcome>, RecipeCliError> {
    find_package_dirs(root)?
        .iter()
        .map(|dir| execute_package_dir(dir, true))
        .collect()
}

/// `recipe verify`: every package under `root`, read only.
pub fn execute_recipe_verify(root: &Path) -> Result<Vec<PackageOutcome>, RecipeCliError> {
    find_package_dirs(root)?
        .iter()
        .map(|dir| execute_package_dir(dir, false))
        .collect()
}

/// Hash tag of the package set of a run (RunKey input, ARCHITECTURE §5-7).
pub const PACKAGE_SET_TAG: &str = "crypto.v3.PackageSet.v1";

/// Every package under `root` compiled read-only: the recipe versions per card kind (the book's
/// `recipes` catalog, id order) and the package set hash (sorted `(id, version, fingerprint)`).
/// A refused package fails the load (a run never starts on a partial catalog).
pub fn load_recipe_catalog(
    root: &Path,
) -> Result<
    (
        std::collections::BTreeMap<
            crypto_domain::scenario::CardKind,
            Vec<crypto_domain::ids::RecipeVersion>,
        >,
        crypto_domain::ids::Digest32,
    ),
    RecipeCliError,
> {
    load_original_recipe_catalog(root)?.build_catalog()
}

/// Exact packages compiled by the original scan. Recovery never scans mutable membership.
pub(crate) struct OriginalRecipeCatalog {
    packages: Vec<CompiledPackage>,
}
#[derive(serde::Serialize)]
#[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
pub(crate) struct RecipeCatalogCapture<'a> {
    packages: Vec<(
        &'a crypto_scenario::recipe::RecipePackage,
        &'a crypto_scenario::recipe::PackageManifest,
    )>,
}
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
#[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
pub(crate) struct RecipeCatalogSnapshot {
    packages: Vec<(
        crypto_scenario::recipe::RecipePackage,
        crypto_scenario::recipe::PackageManifest,
    )>,
}

pub(crate) fn load_original_recipe_catalog(
    root: &Path,
) -> Result<OriginalRecipeCatalog, RecipeCliError> {
    let mut packages = Vec::new();
    for dir in find_package_dirs(root)? {
        let compiled = match compile_dir(&dir)? {
            Ok(compiled) => compiled,
            Err(reason) => {
                return Err(RecipeCliError::Refused {
                    dir: dir.display().to_string(),
                    reason,
                });
            }
        };
        packages.push(compiled);
    }
    Ok(OriginalRecipeCatalog { packages })
}
impl OriginalRecipeCatalog {
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
    pub(crate) fn capture(&self) -> RecipeCatalogCapture<'_> {
        RecipeCatalogCapture {
            packages: self
                .packages
                .iter()
                .map(|p| (&p.package, &p.manifest))
                .collect(),
        }
    }
    pub(crate) fn build_catalog(
        &self,
    ) -> Result<
        (
            std::collections::BTreeMap<
                crypto_domain::scenario::CardKind,
                Vec<crypto_domain::ids::RecipeVersion>,
            >,
            crypto_domain::ids::Digest32,
        ),
        RecipeCliError,
    > {
        let mut catalog: std::collections::BTreeMap<_, Vec<_>> = std::collections::BTreeMap::new();
        let mut members = Vec::new();
        for compiled in &self.packages {
            members.push((
                compiled.manifest.id.0.clone(),
                compiled.manifest.version.clone(),
                compiled.manifest.fingerprint.to_hex(),
            ));
            for kind in &compiled.package.scope.card_kinds {
                catalog
                    .entry(*kind)
                    .or_default()
                    .push(compiled.recipe_version());
            }
        }
        members.sort();
        let digest =
            crypto_domain::ids::canonical_digest(PACKAGE_SET_TAG, &members).map_err(|error| {
                RecipeCliError::Refused {
                    dir: "original recipe catalog".into(),
                    reason: error.to_string(),
                }
            })?;
        Ok((catalog, digest))
    }
}
impl RecipeCatalogSnapshot {
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
    pub(crate) fn restore(self) -> Result<OriginalRecipeCatalog, RecipeCliError> {
        let refuse = |e: &dyn std::fmt::Display| RecipeCliError::Refused {
            dir: "original recipe catalog".into(),
            reason: e.to_string(),
        };
        let mut unique = std::collections::BTreeSet::new();
        let mut previous = None;
        let mut packages = Vec::with_capacity(self.packages.len());
        for (package, manifest) in self.packages {
            let key = (manifest.id.0.clone(), manifest.version.clone());
            if previous.as_ref().is_some_and(|last| last >= &key) {
                return Err(refuse(&"original recipe membership is not in source order"));
            }
            previous = Some(key);
            let bytes = crypto_domain::canonical::encode_canonical(
                &serde_json::to_value(&package).map_err(|e| refuse(&e))?,
            )
            .map_err(|e| refuse(&e))?;
            let package = crypto_scenario::recipe::load_frozen_package(
                &bytes,
                &crypto_scenario::recipe::CampaignCommonBounds::INITIAL,
            )
            .map_err(|e| refuse(&e))?;
            if manifest.schema != crypto_scenario::recipe::compile::MANIFEST_SCHEMA
                || package.id != manifest.id.0
                || package.version != manifest.version
                || package.lifecycle != manifest.lifecycle
                || crypto_domain::ids::canonical_digest(
                    crypto_scenario::recipe::PACKAGE_TAG,
                    &package,
                )
                .map_err(|e| refuse(&e))?
                    != manifest.fingerprint
                || !unique.insert((manifest.id.clone(), manifest.version.clone()))
            {
                return Err(refuse(&"original recipe body/manifest/membership differs"));
            }
            packages.push(CompiledPackage {
                package,
                manifest,
                frozen: bytes,
            });
        }
        if packages.is_empty() {
            return Err(refuse(&"original recipe catalog empty"));
        }
        Ok(OriginalRecipeCatalog { packages })
    }
}
