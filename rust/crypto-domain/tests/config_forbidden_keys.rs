//! T105 (STRATEGY D-8 B군 · ARCHITECTURE.md §6-3 rule 6 · §7-3): a configuration that names a
//! B군 setting fails boot; TOML floats are refused (§5-6). A군 policy flags stay allowed.
use crypto_domain::config::{ConfigError, FORBIDDEN_CONFIG_PREFIXES, validate_config_tree};
use serde_json::json;

#[test]
fn t105_every_b_group_prefix_fails_boot() {
    assert_eq!(
        FORBIDDEN_CONFIG_PREFIXES,
        [
            "manual_kill",
            "thesis_invalidation",
            "data_eligibility",
            "liquidity_eligibility",
            "duplicate_guard",
        ]
    );
    for prefix in FORBIDDEN_CONFIG_PREFIXES {
        let config = json!({ "risk": { "max_leverage": 10 }, prefix: { "enabled": false } });
        assert_eq!(
            validate_config_tree(&config),
            Err(ConfigError::ForbiddenKey {
                path: prefix.to_string(),
                prefix,
            }),
            "{prefix}"
        );
    }
}

#[test]
fn t105_forbidden_key_is_found_at_any_depth_and_spelling() {
    let cases = [
        (
            json!({ "risk": { "duplicate_guard_s": 5 } }),
            "risk.duplicate_guard_s",
            "duplicate_guard",
        ),
        (
            json!({ "manual_kill_enabled": true }),
            "manual_kill_enabled",
            "manual_kill",
        ),
        (
            json!({ "Manual_Kill": { "on": true } }),
            "Manual_Kill",
            "manual_kill",
        ),
        (
            json!({ "data-eligibility": "off" }),
            "data-eligibility",
            "data_eligibility",
        ),
        (
            json!({ "stage": [ { "id": 1 }, { "LIQUIDITY_ELIGIBILITY_MIN": "0.5" } ] }),
            "stage[1].LIQUIDITY_ELIGIBILITY_MIN",
            "liquidity_eligibility",
        ),
        (
            json!({ "risk.thesis_invalidation": 1 }),
            "risk.thesis_invalidation",
            "thesis_invalidation",
        ),
    ];
    for (config, path, prefix) in cases {
        assert_eq!(
            validate_config_tree(&config),
            Err(ConfigError::ForbiddenKey {
                path: path.to_string(),
                prefix,
            }),
            "{config}"
        );
    }
}

#[test]
fn t105_a_group_policy_flags_and_plain_values_pass() {
    let config = json!({
        "daily_loss_kill": { "enabled": false },
        "heat_limit": { "enabled": false },
        "cluster_limit": { "enabled": false },
        "risk": { "max_total_margin_fraction": "0.25", "max_leverage": 10, "margin_mode": "ISOLATED" },
        "manage": { "kill_switch_note": "kill is an inbox command, not a setting", "guard_ms": 500 },
        "tags": ["duplicate_guard"],
        "empty": {},
        "none": null,
    });
    assert_eq!(validate_config_tree(&config), Ok(()));
}

#[test]
fn toml_float_is_refused_anywhere() {
    for (config, path) in [
        (json!({ "risk": { "r_fraction": 0.01 } }), "risk.r_fraction"),
        (json!({ "grid": [1, 2.5] }), "grid[1]"),
        (json!(1.0), ""),
    ] {
        assert_eq!(
            validate_config_tree(&config),
            Err(ConfigError::Float {
                path: path.to_string()
            }),
            "{config}"
        );
    }
}
