//! Configuration tree guard (ARCHITECTURE.md §5-6 · §6-3 rule 6; STRATEGY D-8 B군, T105). No IO.
//!
//! D-8 B군 (manual kill, thesis invalidation, data eligibility, liquidity eligibility, duplicate
//! guard) are code invariants, not settings: a configuration that names one of
//! [`FORBIDDEN_CONFIG_PREFIXES`] fails boot. TOML floats are forbidden too (integers with a unit
//! suffix or decimal strings such as `"0.25"`). The runtime loader parses TOML into a
//! `serde_json::Value` and calls [`validate_config_tree`] before anything reads it.
use serde_json::Value;

/// Key prefixes whose presence fails boot (§6-3 rule 6, D-8 B군).
pub const FORBIDDEN_CONFIG_PREFIXES: [&str; 5] = [
    "manual_kill",
    "thesis_invalidation",
    "data_eligibility",
    "liquidity_eligibility",
    "duplicate_guard",
];

/// Why a configuration tree was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ConfigError {
    #[error(
        "config key `{path}` uses forbidden prefix `{prefix}` (D-8 B군 is a code invariant, T105)"
    )]
    ForbiddenKey { path: String, prefix: &'static str },
    #[error("config value at `{path}` is a float; use an integer with a unit or a decimal string")]
    Float { path: String },
}

/// Walks every table (and every table inside an array) of `root`: a key segment that starts with
/// a forbidden prefix, compared ASCII-case-insensitively with `-` read as `_`, is refused wherever
/// it appears (`manual_kill.enabled`, `risk.duplicate_guard_s`, `"Manual-Kill"`, a quoted
/// `"risk.manual_kill"`); so is a float anywhere. The first violation in key order is reported.
pub fn validate_config_tree(root: &Value) -> Result<(), ConfigError> {
    let mut path = String::new();
    walk(root, &mut path)
}

fn walk(value: &Value, path: &mut String) -> Result<(), ConfigError> {
    match value {
        Value::Object(map) => {
            for (key, item) in map {
                let parent_len = path.len();
                if !path.is_empty() {
                    path.push('.');
                }
                path.push_str(key);
                if let Some(prefix) = find_forbidden_prefix(key) {
                    return Err(ConfigError::ForbiddenKey {
                        path: path.clone(),
                        prefix,
                    });
                }
                walk(item, path)?;
                path.truncate(parent_len);
            }
            Ok(())
        }
        Value::Array(items) => {
            for (index, item) in items.iter().enumerate() {
                let parent_len = path.len();
                path.push_str(&format!("[{index}]"));
                walk(item, path)?;
                path.truncate(parent_len);
            }
            Ok(())
        }
        Value::Number(number) if number.is_f64() => Err(ConfigError::Float { path: path.clone() }),
        Value::Null | Value::Bool(_) | Value::Number(_) | Value::String(_) => Ok(()),
    }
}

fn find_forbidden_prefix(key: &str) -> Option<&'static str> {
    let normalized: String = key
        .chars()
        .map(|c| {
            if c == '-' {
                '_'
            } else {
                c.to_ascii_lowercase()
            }
        })
        .collect();
    normalized.split('.').find_map(|segment| {
        FORBIDDEN_CONFIG_PREFIXES
            .into_iter()
            .find(|prefix| segment.starts_with(prefix))
    })
}
