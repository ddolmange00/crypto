//! Recipe packages: contract, compiler and catalog (STRATEGY §5 PB-CORE · PB01~PB05 · §15 D-19;
//! ARCHITECTURE §1-1 "트리거 문법·레시피 컴파일러", §9 `strategies/packages/<ID>/<VERSION>/`;
//! PLAN I27 C50-08 · C50-10). Kernel: no IO — the runtime (`crypto-runtime recipe`) reads
//! `strategy.toml` and writes `strategy.spkg.json` + `manifest.json`.
//!
//! Public API: [`compile_package`] (TOML → validated, frozen, fingerprinted package),
//! [`load_frozen_package`] (frozen bytes → package, canonical check) and [`RecipeCatalog`]
//! (packages by id/version, lookup by card variant for `allowed_recipes[]`). A new Tier A package
//! is data only: no enum of recipe ids exists in code (C50-10).
//!
//! Decisions (canon silent):
//! - **Stage feeds are checked against the SC-CORE stage table** ([`grammar::stage_qualifiers`]):
//!   PB-CORE says price/time box/cancel follow SC-CORE and a recipe only supplies trigger events,
//!   so an event outside the variant's qualifying set would change the card's qualification. A
//!   recipe may list fewer events (tighten) or skip stages.
//! - **HARD_INVALIDATION must restate the whole pair-fire rule of every supported kind** and
//!   nothing else ([`grammar::pair_fire_predicates`]; MGMT-00, §14-8 D37 "HARD_INVALIDATION = 짝
//!   발화·S_close·SCOUT_UNCONFIRMED·체크포인트·KILL_FLATTEN만"): dropping part of it would loosen the
//!   exit, adding a weapon disqualifier would re-create the demoted P1 FULL_EXIT.
//! - **`sTF 새 HL(k_trail)` is the trigger `NEW_SWING_CONFIRMED`** (SC-CORE CONVICTION, MGMT-00
//!   CONTINUATION_PROOF; added to `TriggerEventKind` 2026-09-26). The E_rt breach is a protection
//!   event, not a trigger: package predicate `protection = E_RT_BREACH` (MGMT-05).
//! - **Build zone widths are ceilings, not prices**: CONVICTION 0.5·A_s, PYRAMID ① 0.10·A_pin,
//!   PYRAMID ② cap 0.15·A_pin ([`bounds::CampaignCommonBounds`]); a package may declare narrower.
//! - **The source hash normalizes CRLF to LF** (the host checks out with `core.autocrlf=true`);
//!   the fingerprint is over parsed values and never depends on the source bytes.
use std::collections::BTreeMap;

use crypto_domain::ids::RecipeId;
use crypto_domain::scenario::CardVariant;

pub mod bounds;
pub mod compile;
pub mod decimal;
pub mod error;
pub mod grammar;
pub mod package;
pub mod validate;

pub use bounds::CampaignCommonBounds;
pub use compile::{
    CompiledPackage, PACKAGE_TAG, PackageManifest, compile_package, compile_package_with,
    compute_source_hash, load_frozen_package, parse_package_toml,
};
pub use error::RecipeError;
pub use package::RecipePackage;
pub use validate::validate_package;

/// Compiled packages keyed by `(id, version)`.
#[derive(Debug, Clone, Default)]
pub struct RecipeCatalog {
    packages: BTreeMap<(String, String), CompiledPackage>,
}

impl RecipeCatalog {
    /// Adds `package`; a second package with the same id and version is refused (a version is
    /// immutable once published, ARCHITECTURE §5-10 포지션 pin).
    pub fn insert(&mut self, package: CompiledPackage) -> Result<(), RecipeError> {
        let key = (
            package.manifest.id.0.clone(),
            package.manifest.version.clone(),
        );
        if self.packages.contains_key(&key) {
            return Err(RecipeError::rule(
                "catalog.unique",
                format!("{} {} is already loaded", key.0, key.1),
            ));
        }
        self.packages.insert(key, package);
        Ok(())
    }

    pub fn fetch(&self, id: &str, version: &str) -> Option<&CompiledPackage> {
        self.packages.get(&(id.to_string(), version.to_string()))
    }

    pub fn len(&self) -> usize {
        self.packages.len()
    }

    pub fn is_empty(&self) -> bool {
        self.packages.is_empty()
    }

    /// Recipe ids supporting `variant`, in id order (a card's `allowed_recipes[]` candidates).
    pub fn recipes_for_variant(&self, variant: CardVariant) -> Vec<RecipeId> {
        let mut ids: Vec<RecipeId> = self
            .packages
            .values()
            .filter(|compiled| compiled.package.scope.variants.contains(&variant))
            .map(|compiled| compiled.manifest.id.clone())
            .collect();
        ids.dedup();
        ids
    }
}
