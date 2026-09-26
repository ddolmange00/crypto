//! Why a package was refused.
use crypto_domain::config::ConfigError;
use crypto_domain::error::ContractError;

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum RecipeError {
    /// Not TOML (syntax, duplicate key).
    #[error("TOML syntax: {detail}")]
    TomlSyntax { detail: String },
    /// Float anywhere or a D-8 B군 key (ARCHITECTURE §5-6, `validate_config_tree`).
    #[error(transparent)]
    ConfigTree(#[from] ConfigError),
    /// A card-owned field (PB-CORE: targets, pair card, alignment tag, I, E; SC-CORE 시나리오 row).
    #[error("`{path}` is owned by the ScenarioCard, not by a recipe (STRATEGY §5 PB-CORE)")]
    CardOwnedKey { path: String },
    /// Unknown key, missing key or wrong type against the package contract.
    #[error("package shape: {detail}")]
    Shape { detail: String },
    /// A PB-CORE / SC-CORE rule does not hold.
    #[error("package rule `{rule}`: {detail}")]
    Rule { rule: &'static str, detail: String },
    /// A value that would loosen the Campaign common policy.
    #[error("package loosens the common policy: {detail} (STRATEGY §5 PB-CORE: tighten only)")]
    Loosening { detail: String },
    /// Canonical encoding or digest failure (§5-6).
    #[error(transparent)]
    Canonical(#[from] ContractError),
    /// Frozen bytes that are not the canonical encoding of a valid package.
    #[error("frozen package is not canonical: {detail}")]
    NotCanonical { detail: String },
}

impl RecipeError {
    pub(crate) fn rule(rule: &'static str, detail: impl Into<String>) -> RecipeError {
        RecipeError::Rule {
            rule,
            detail: detail.into(),
        }
    }
}
