//! Compiler: TOML text → typed package → validation → frozen canonical JSON → fingerprint →
//! manifest (PLAN I27 C50-08; ARCHITECTURE §5-6). Pure: the caller passes text and bytes.
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crypto_domain::canonical::{encode_canonical, tagged_hash};
use crypto_domain::config::validate_config_tree;
use crypto_domain::ids::{Digest32, RecipeId, RecipeVersion, canonical_digest};

use super::bounds::CampaignCommonBounds;
use super::error::RecipeError;
use super::package::{Lifecycle, RecipePackage};
use super::validate::validate_package;

/// Fingerprint tag of the frozen package (§5-6 tag form).
pub const PACKAGE_TAG: &str = "crypto.v3.StrategyPackage.v1";
/// Tag of the source hash (file integrity, not a decision identity — §5-6 last bullet).
pub const PACKAGE_SOURCE_TAG: &str = "crypto.v3.StrategyPackageSource.v1";
/// Value of the manifest `schema` field.
pub const MANIFEST_SCHEMA: &str = "crypto.v3.strategy_package_manifest.v1";

/// Keys owned by the ScenarioCard (PB-CORE "목표 좌표·짝 카드·정렬 태그·논지선 I·비상선 E는
/// ScenarioCard가 소유"; SC-CORE 시나리오 row "앵커 구역·접근 방향·짝·분기·…·여지·TTL은 카드가
/// 준다"). Refused anywhere in the tree with a dedicated error.
pub const CARD_OWNED_KEYS: &[&str] = &[
    "alignment",
    "anchor_zone",
    "approach_side",
    "blue_sky",
    "branch",
    "emergency_line",
    "emergency_px",
    "net_room_r",
    "pair",
    "pair_card",
    "t1",
    "t1_near",
    "t2",
    "target",
    "targets",
    "thesis_line",
    "thesis_px",
    "ttl",
    "ttl_bars",
];

/// `manifest.json` next to each `strategy.spkg.json`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackageManifest {
    pub schema: String,
    pub id: RecipeId,
    pub version: String,
    pub lifecycle: Lifecycle,
    /// `canonical_digest(PACKAGE_TAG, package)` = tagged hash of the `.spkg.json` bytes.
    pub fingerprint: Digest32,
    /// `SHA-256(PACKAGE_SOURCE_TAG ‖ 0x00 ‖ TOML bytes with CRLF → LF)`.
    pub source_hash: Digest32,
}

/// A compiled package: the typed value, its frozen bytes and manifest.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompiledPackage {
    pub package: RecipePackage,
    /// Canonical JSON (`strategy.spkg.json` content, no trailing newline).
    pub frozen: Vec<u8>,
    pub manifest: PackageManifest,
}

impl CompiledPackage {
    pub fn recipe_version(&self) -> RecipeVersion {
        RecipeVersion {
            recipe_id: self.manifest.id.clone(),
            version: self.manifest.version.clone(),
        }
    }

    /// Canonical bytes of the manifest (`manifest.json` content, no trailing newline).
    pub fn manifest_bytes(&self) -> Result<Vec<u8>, RecipeError> {
        freeze_value(&self.manifest)
    }
}

pub(crate) fn freeze_value<T: Serialize>(value: &T) -> Result<Vec<u8>, RecipeError> {
    let json = serde_json::to_value(value).map_err(|error| RecipeError::Shape {
        detail: error.to_string(),
    })?;
    encode_canonical(&json).map_err(|error| RecipeError::Canonical(error.into()))
}

fn find_card_owned_key(value: &Value, path: &mut String) -> Option<String> {
    match value {
        Value::Object(map) => map.iter().find_map(|(key, item)| {
            let parent = path.len();
            path.push('.');
            path.push_str(key);
            let hit = if CARD_OWNED_KEYS.contains(&key.as_str()) {
                Some(path.clone())
            } else {
                find_card_owned_key(item, path)
            };
            path.truncate(parent);
            hit
        }),
        Value::Array(items) => items.iter().enumerate().find_map(|(index, item)| {
            let parent = path.len();
            path.push_str(&format!("[{index}]"));
            let hit = find_card_owned_key(item, path);
            path.truncate(parent);
            hit
        }),
        _ => None,
    }
}

/// TOML text → typed package (syntax, float/D-8 guard, card-owned keys, shape). No validation.
pub fn parse_package_toml(text: &str) -> Result<RecipePackage, RecipeError> {
    let table: toml::Table =
        text.parse()
            .map_err(|error: toml::de::Error| RecipeError::TomlSyntax {
                detail: error.to_string(),
            })?;
    let tree = serde_json::to_value(&table).map_err(|error| RecipeError::Shape {
        detail: error.to_string(),
    })?;
    validate_config_tree(&tree)?;
    let mut path = String::from("$");
    if let Some(path) = find_card_owned_key(&tree, &mut path) {
        return Err(RecipeError::CardOwnedKey { path });
    }
    serde_json::from_value(tree).map_err(|error| RecipeError::Shape {
        detail: error.to_string(),
    })
}

/// `SHA-256(PACKAGE_SOURCE_TAG ‖ 0x00 ‖ source)` with CRLF normalized to LF, so a checkout with
/// `core.autocrlf=true` keeps the same source hash (the fingerprint never depends on it).
pub fn compute_source_hash(toml_bytes: &[u8]) -> Digest32 {
    let mut normalized = Vec::with_capacity(toml_bytes.len());
    let mut bytes = toml_bytes.iter().peekable();
    while let Some(&byte) = bytes.next() {
        if byte == b'\r' && bytes.peek() == Some(&&b'\n') {
            continue;
        }
        normalized.push(byte);
    }
    Digest32(tagged_hash(PACKAGE_SOURCE_TAG, &normalized))
}

/// The whole compiler against the canon's initial bounds.
pub fn compile_package(text: &str) -> Result<CompiledPackage, RecipeError> {
    compile_package_with(text, &CampaignCommonBounds::INITIAL)
}

/// The whole compiler against explicit common-policy bounds.
pub fn compile_package_with(
    text: &str,
    bounds: &CampaignCommonBounds,
) -> Result<CompiledPackage, RecipeError> {
    let package = parse_package_toml(text)?;
    validate_package(&package, bounds)?;
    let frozen = freeze_value(&package)?;
    let fingerprint = canonical_digest(PACKAGE_TAG, &package)?;
    let manifest = PackageManifest {
        schema: MANIFEST_SCHEMA.to_string(),
        id: RecipeId(package.id.clone()),
        version: package.version.clone(),
        lifecycle: package.lifecycle,
        fingerprint,
        source_hash: compute_source_hash(text.as_bytes()),
    };
    Ok(CompiledPackage {
        package,
        frozen,
        manifest,
    })
}

/// Frozen `.spkg.json` bytes → package: parsed, re-validated and required to be byte-identical to
/// its own canonical encoding (a hand-edited or reformatted file is refused).
pub fn load_frozen_package(
    frozen: &[u8],
    bounds: &CampaignCommonBounds,
) -> Result<RecipePackage, RecipeError> {
    let package: RecipePackage =
        serde_json::from_slice(frozen).map_err(|error| RecipeError::NotCanonical {
            detail: error.to_string(),
        })?;
    validate_package(&package, bounds)?;
    if freeze_value(&package)? != frozen {
        return Err(RecipeError::NotCanonical {
            detail: "bytes differ from the canonical encoding".to_string(),
        });
    }
    Ok(package)
}
