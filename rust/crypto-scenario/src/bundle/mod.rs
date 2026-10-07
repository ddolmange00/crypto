//! Full strategy bundle compiler and immutable catalog. Does not activate or execute a package.
pub mod binding;
pub mod candidates;
pub mod compile;
pub mod conditions;
pub mod entry;
pub mod expression;
pub mod facts;
pub mod management;
pub mod management_axes;
pub mod management_axis_conditions;
pub mod management_conditions;
pub mod management_event_conditions;
pub mod program;
pub mod readiness;
pub mod recipe_ir;
pub mod source;
pub mod stages;
pub mod support;
pub mod take_profit;
mod validate;

use crate::recipe::RecipeError;
pub use compile::{BundleIr, BundleManifest, CompiledBundle, compile_bundle, load_frozen_bundle};
use crypto_domain::strategy::PackageKey;
use std::collections::BTreeMap;

#[derive(Debug, Clone, Default)]
pub struct BundleCatalog {
    packages: BTreeMap<PackageKey, CompiledBundle>,
}

impl BundleCatalog {
    pub fn insert(&mut self, bundle: CompiledBundle) -> Result<(), RecipeError> {
        let key = bundle.manifest.key.clone();
        if self.packages.contains_key(&key) {
            return Err(RecipeError::rule(
                "bundle.catalog.unique",
                format!("immutable id/version already loaded: {key:?}"),
            ));
        }
        self.packages.insert(key, bundle);
        Ok(())
    }
    pub fn fetch(&self, key: &PackageKey) -> Option<&CompiledBundle> {
        self.packages.get(key)
    }
    pub fn len(&self) -> usize {
        self.packages.len()
    }
    pub fn is_empty(&self) -> bool {
        self.packages.is_empty()
    }
    pub fn iter(&self) -> impl Iterator<Item = (&PackageKey, &CompiledBundle)> {
        self.packages.iter()
    }
}
