//! Identity and compatibility contracts of full strategy bundles. No IO or execution authority.
use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};

use crate::ids::Digest32;

pub const BUNDLE_SCHEMA: &str = "crypto.v3.strategy_bundle.v1";
pub const BUNDLE_IR_SCHEMA: &str = "crypto.v3.strategy_bundle_ir.v1";
pub const RECIPE_ADAPTER_VERSION: &str = "crypto.v3.recipe_adapter.v1";

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackageKey {
    pub id: String,
    pub version: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackageRef {
    pub key: PackageKey,
    pub content_hash: Digest32,
}

/// Owners whose semantics must be available before a bundle is admitted.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Primitive {
    Map,
    Lsm,
    Trend,
    Scenario,
    Entry,
    Management,
    RecipeAdapter,
}

pub const BUNDLE_PRIMITIVES: [Primitive; 7] = [
    Primitive::Map,
    Primitive::Lsm,
    Primitive::Trend,
    Primitive::Scenario,
    Primitive::Entry,
    Primitive::Management,
    Primitive::RecipeAdapter,
];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleCompatibility {
    pub engine_versions: BTreeSet<String>,
    pub primitives: BTreeMap<Primitive, String>,
}

/// Compiler context, supplied by the assembly owner, never by the strategy declaration.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AvailablePrimitives {
    pub engine_version: String,
    pub versions: BTreeMap<Primitive, String>,
}

impl AvailablePrimitives {
    /// §12 v3_initial implementation owners are versioned together with the kernel bump handle.
    pub fn v3_initial(engine_version: &str) -> Self {
        let version = |owner: &str| format!("{owner}:v3_initial:{engine_version}");
        Self {
            engine_version: engine_version.to_string(),
            versions: BTreeMap::from([
                (Primitive::Map, version("map")),
                (Primitive::Lsm, version("lsm")),
                (Primitive::Trend, version("trend")),
                (Primitive::Scenario, version("scenario")),
                (Primitive::Entry, version("entry")),
                (Primitive::Management, version("campaign")),
                (Primitive::RecipeAdapter, RECIPE_ADAPTER_VERSION.to_string()),
            ]),
        }
    }
}
