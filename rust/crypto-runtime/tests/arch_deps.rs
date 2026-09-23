//! Dependency architecture test (ARCHITECTURE.md §1-2 · §1-4 · §7-3, PLAN I20-c C10-10 · T137).
//!
//! Reads the declared direct dependencies of every workspace member with
//! `cargo metadata --no-deps` and checks them against the §1-2 · §1-4 rules: the member set is
//! exactly `WORKSPACE_MEMBERS`; kernel crates follow the chain and otherwise use only
//! `KERNEL_EXTERNAL_ALLOWLIST`; crypto-store sees only crypto-domain among members; no member
//! switches on another member's optional-only feature (`sql`, `live` or an alias of them). It scans
//! `Cargo.lock` for signing crates and checks the resolved default/`live` feature set keeps
//! `serde_json` without `preserve_order` (§5-6 canonical encoding relies on BTreeMap-sorted
//! objects). No network: every cargo call runs with `--offline --locked`.
//!
//! The rules are pure functions over plain data (`evaluate_dependency_rules`,
//! `evaluate_lock_packages`, `evaluate_resolved_features`); the `negative_*` tests feed them
//! synthetic violating graphs so each rule is proven to fire.
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::Command;

use serde_json::Value;

/// Kernel chain in dependency order: a crate may only look backwards (§1-2).
const KERNEL_CHAIN: &[&str] = &[
    "crypto-domain",
    "crypto-data",
    "crypto-map",
    "crypto-scenario",
    "crypto-campaign",
    "crypto-shadow",
];
const CONTRACT_CRATE: &str = "crypto-domain";
const WORKSPACE_MEMBERS: &[&str] = &[
    "crypto-domain",
    "crypto-data",
    "crypto-map",
    "crypto-scenario",
    "crypto-campaign",
    "crypto-shadow",
    "crypto-store",
    "crypto-runtime",
    "crypto-surface",
    "crypto-py",
];

/// The only crates a kernel crate may declare besides earlier kernel-chain members, in every
/// dependency kind (§1-1 dependency column, §1-4 row 1): `(crate, owner)`, owner `None` = every
/// kernel crate. Everything else is rejected — the store/runtime/surface/py layer, IO and network
/// crates (tokio, reqwest, tungstenite, mio, socket2, ureq, libc, arrow, parquet, rusqlite,
/// datafusion …) and any crate nobody reviewed for the kernel.
const KERNEL_EXTERNAL_ALLOWLIST: &[(&str, Option<&str>)] = &[
    ("chrono", None),
    ("serde", None),
    ("serde_json", None),
    ("sha2", None),
    ("thiserror", None),
    ("tracing", None),
    ("toml", Some("crypto-scenario")),
];

/// crypto-store depends on no workspace member except `CONTRACT_CRATE` (§1-2).
const STORE_CRATE: &str = "crypto-store";

/// surface → store·campaign·shadow·runtime and py → runtime are forbidden (§1-2 · §1-4 row 2).
const CONSUMER_FORBIDDEN: &[(&str, &[&str])] = &[
    (
        "crypto-surface",
        &[
            "crypto-store",
            "crypto-campaign",
            "crypto-shadow",
            "crypto-runtime",
            "crypto-py",
            "rusqlite",
            "libsqlite3-sys",
        ],
    ),
    (
        "crypto-py",
        &["crypto-runtime", "crypto-store", "crypto-surface"],
    ),
];

/// Optional-only dependencies: (dependency, only allowed owner, feature that must enable it).
/// The dependency must be `optional = true`, enabled by that feature and not by `default`.
const OPTIONAL_ONLY: &[(&str, &str, &str)] = &[
    ("reqwest", "crypto-runtime", "live"),
    ("tokio-tungstenite", "crypto-runtime", "live"),
    ("tungstenite", "crypto-runtime", "live"),
    ("datafusion", "crypto-store", "sql"),
];

/// Direct dependency forbidden in every member and every dependency kind (§1-4 row 4 · §5-8).
/// `ring` / `aws-lc-rs` stay allowed as rustls transitive dependencies (direct only is banned).
const FORBIDDEN_EVERYWHERE: &[&str] = &[
    "hmac",
    "ed25519-dalek",
    "rsa",
    "ring",
    "aws-lc-rs",
    "jsonwebtoken",
    "openssl",
    "p256",
    "k256",
    "ecdsa",
    "rand",
    "rand_core",
    "rand_chacha",
];

/// Signing crates that must not appear anywhere in Cargo.lock (§1-4 row 5). Exact package names:
/// `openssl-probe` (certificate path lookup, no signing) stays allowed.
const LOCK_FORBIDDEN: &[&str] = &[
    "hmac",
    "ed25519-dalek",
    "ed25519",
    "rsa",
    "jsonwebtoken",
    "signature",
    "openssl",
    "p256",
    "k256",
    "ecdsa",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum DepKind {
    Normal,
    Dev,
    Build,
}

#[derive(Debug, Clone)]
struct DeclaredDep {
    /// Package name.
    name: String,
    /// Local name (`foo = { package = "bar" }` → `foo`) used in `[features]` entries.
    rename: Option<String>,
    kind: DepKind,
    optional: bool,
    features: Vec<String>,
}

#[derive(Debug, Clone)]
struct Member {
    name: String,
    deps: Vec<DeclaredDep>,
    features: BTreeMap<String, Vec<String>>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Violation {
    rule: &'static str,
    detail: String,
}

fn violation(rule: &'static str, detail: String) -> Violation {
    Violation { rule, detail }
}

fn is_kernel_external_allowed(owner: &str, dep: &str) -> bool {
    KERNEL_EXTERNAL_ALLOWLIST
        .iter()
        .any(|(name, only)| *name == dep && only.is_none_or(|o| o == owner))
}

fn kernel_rank(name: &str) -> Option<usize> {
    KERNEL_CHAIN
        .iter()
        .position(|crate_name| *crate_name == name)
}

/// Dependencies switched on by `feature`, following feature → feature references.
/// Entries: `dep:x` and `x/f` enable `x`, `x?/f` does not, a plain name is a feature or an
/// implicit optional-dependency feature.
fn calculate_feature_closure(member: &Member, feature: &str) -> Vec<String> {
    let mut enabled_deps = Vec::new();
    let mut seen = Vec::new();
    let mut stack = vec![feature.to_string()];
    while let Some(current) = stack.pop() {
        if seen.contains(&current) {
            continue;
        }
        seen.push(current.clone());
        let Some(entries) = member.features.get(&current) else {
            if member.deps.iter().any(|d| d.optional && d.name == current) {
                enabled_deps.push(current);
            }
            continue;
        };
        for entry in entries {
            if let Some(dep) = entry.strip_prefix("dep:") {
                enabled_deps.push(dep.to_string());
            } else if let Some((dep, _)) = entry.split_once('/') {
                if !dep.ends_with('?') {
                    enabled_deps.push(dep.to_string());
                }
            } else {
                stack.push(entry.clone());
            }
        }
    }
    enabled_deps.sort();
    enabled_deps.dedup();
    enabled_deps
}

/// §1-4 dependency rules over declared direct dependencies (all kinds: normal, dev, build).
fn evaluate_dependency_rules(members: &[Member]) -> Vec<Violation> {
    let mut out = evaluate_member_set(members);
    for member in members {
        for dep in &member.deps {
            let edge = format!("{} -> {} ({:?})", member.name, dep.name, dep.kind);
            if let Some(from) = kernel_rank(&member.name) {
                out.extend(evaluate_kernel_edge(&member.name, from, &dep.name, &edge));
            }
            if member.name == STORE_CRATE
                && dep.name != CONTRACT_CRATE
                && members.iter().any(|m| m.name == dep.name)
            {
                out.push(violation("store-member-dep", edge.clone()));
            }
            for (consumer, banned) in CONSUMER_FORBIDDEN {
                if member.name == *consumer && banned.contains(&dep.name.as_str()) {
                    out.push(violation("consumer-forbidden-dep", edge.clone()));
                }
            }
            if FORBIDDEN_EVERYWHERE.contains(&dep.name.as_str()) {
                out.push(violation("forbidden-direct-dep", edge.clone()));
            }
            if dep.name == "serde_json" && dep.features.iter().any(|f| f == "preserve_order") {
                out.push(violation("serde-json-preserve-order", edge.clone()));
            }
            out.extend(evaluate_optional_only(member, dep, &edge));
        }
    }
    out.extend(evaluate_member_feature_requests(members));
    out
}

/// The member set is exactly `WORKSPACE_MEMBERS`: a missing crate and a new, unreviewed member
/// (which no rule here knows) both fail.
fn evaluate_member_set(members: &[Member]) -> Vec<Violation> {
    let mut out = Vec::new();
    for expected in WORKSPACE_MEMBERS {
        if !members.iter().any(|m| m.name == *expected) {
            out.push(violation(
                "missing-member",
                format!("{expected} not found in cargo metadata"),
            ));
        }
    }
    for member in members {
        if !WORKSPACE_MEMBERS.contains(&member.name.as_str()) {
            out.push(violation(
                "unexpected-member",
                format!("{} is not in WORKSPACE_MEMBERS", member.name),
            ));
        }
    }
    out
}

/// Kernel edge `owner -> dep`: kernel members only backwards along the chain (skipping only to
/// the contract crate), anything else only from `KERNEL_EXTERNAL_ALLOWLIST`.
fn evaluate_kernel_edge(owner: &str, from: usize, dep: &str, edge: &str) -> Option<Violation> {
    match kernel_rank(dep) {
        Some(to) if to >= from => Some(violation("kernel-back-reference", edge.to_string())),
        Some(to) if to + 1 != from && dep != CONTRACT_CRATE => {
            Some(violation("kernel-skip-edge", edge.to_string()))
        }
        Some(_) => None,
        None if is_kernel_external_allowed(owner, dep) => None,
        None => Some(violation("kernel-dep-not-allowlisted", edge.to_string())),
    }
}

/// `OPTIONAL_ONLY` placement: right owner, optional normal dependency, behind its feature, not on
/// by default.
fn evaluate_optional_only(member: &Member, dep: &DeclaredDep, edge: &str) -> Vec<Violation> {
    let mut out = Vec::new();
    for (optional_dep, owner, feature) in OPTIONAL_ONLY {
        if dep.name != *optional_dep {
            continue;
        }
        if member.name != *owner {
            out.push(violation("optional-only-wrong-owner", edge.to_string()));
            continue;
        }
        if !dep.optional || dep.kind != DepKind::Normal {
            out.push(violation("optional-only-not-optional", edge.to_string()));
        }
        if !calculate_feature_closure(member, feature).contains(&dep.name) {
            out.push(violation(
                "optional-only-not-behind-feature",
                format!("{edge} is not enabled by feature `{feature}`"),
            ));
        }
        if calculate_feature_closure(member, "default").contains(&dep.name) {
            out.push(violation(
                "optional-only-on-by-default",
                format!("{edge} is enabled by the default feature set"),
            ));
        }
    }
    out
}

/// Features of other workspace members that `member` switches on, as `(target member, feature)`:
/// from dependency declarations (`crypto-store = { features = ["sql"] }`) and from its own feature
/// table (`"crypto-store/sql"`, `"crypto-store?/sql"`, renamed dependencies included).
fn read_member_feature_requests<'a>(
    member: &Member,
    members: &'a [Member],
) -> Vec<(&'a Member, String)> {
    let find_member = |name: &str| members.iter().find(|m| m.name == name);
    let mut requests = Vec::new();
    for dep in &member.deps {
        if let Some(target) = find_member(&dep.name) {
            requests.extend(dep.features.iter().map(|f| (target, f.clone())));
        }
    }
    for entry in member.features.values().flatten() {
        let Some((key, feature)) = entry.split_once('/') else {
            continue;
        };
        let key = key.trim_end_matches('?');
        if let Some(dep) = member
            .deps
            .iter()
            .find(|d| d.rename.as_deref().unwrap_or(&d.name) == key)
            && let Some(target) = find_member(&dep.name)
        {
            requests.push((target, feature.to_string()));
        }
    }
    requests
}

/// No member switches on a feature of another member whose closure enables that member's
/// optional-only dependency (`crypto-store/sql`, `crypto-runtime/live` or any alias of them):
/// DataFusion and the network stack stay behind the owner's own flag (§1-1 · §3-8).
fn evaluate_member_feature_requests(members: &[Member]) -> Vec<Violation> {
    let mut out = Vec::new();
    for member in members {
        for (target, feature) in read_member_feature_requests(member, members) {
            let reached: Vec<String> = calculate_feature_closure(target, &feature)
                .into_iter()
                .filter(|dep| {
                    OPTIONAL_ONLY
                        .iter()
                        .any(|(name, owner, _)| name == dep && *owner == target.name)
                })
                .collect();
            if !reached.is_empty() {
                out.push(violation(
                    "member-enables-optional-feature",
                    format!(
                        "{} -> {}/{feature} enables {}",
                        member.name,
                        target.name,
                        reached.join(", ")
                    ),
                ));
            }
        }
    }
    out
}

/// Package names in Cargo.lock that are signing crates (§1-4 row 5).
fn evaluate_lock_packages(package_names: &[String]) -> Vec<Violation> {
    package_names
        .iter()
        .filter(|name| LOCK_FORBIDDEN.contains(&name.as_str()))
        .map(|name| violation("lock-signing-crate", name.clone()))
        .collect()
}

/// Resolved (unified) features: serde_json must not run with `preserve_order` (§5-6).
fn evaluate_resolved_features(resolved: &[(String, Vec<String>)]) -> Vec<Violation> {
    resolved
        .iter()
        .filter(|(name, features)| {
            name == "serde_json" && features.iter().any(|f| f == "preserve_order")
        })
        .map(|(name, _)| violation("serde-json-preserve-order-resolved", name.clone()))
        .collect()
}

// ---------------------------------------------------------------------------------------------
// cargo metadata / Cargo.lock readers
// ---------------------------------------------------------------------------------------------

fn workspace_manifest() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("Cargo.toml")
}

fn read_cargo_metadata(extra_args: &[&str]) -> Result<Value, String> {
    let manifest = workspace_manifest();
    let output = Command::new(env!("CARGO"))
        .args(["metadata", "--format-version", "1", "--offline", "--locked"])
        .args(extra_args)
        .arg("--manifest-path")
        .arg(&manifest)
        .output()
        .map_err(|e| format!("failed to run cargo metadata: {e}"))?;
    if !output.status.success() {
        return Err(format!(
            "cargo metadata {extra_args:?} failed ({}): {}",
            output.status,
            String::from_utf8_lossy(&output.stderr)
        ));
    }
    serde_json::from_slice(&output.stdout).map_err(|e| format!("cargo metadata JSON: {e}"))
}

fn read_str(value: &Value, key: &str) -> Result<String, String> {
    value
        .get(key)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| format!("cargo metadata: missing string field `{key}`"))
}

fn read_array<'a>(value: &'a Value, key: &str) -> Result<&'a Vec<Value>, String> {
    value
        .get(key)
        .and_then(Value::as_array)
        .ok_or_else(|| format!("cargo metadata: missing array field `{key}`"))
}

fn read_string_list(value: &Value, what: &str) -> Result<Vec<String>, String> {
    value
        .as_array()
        .ok_or_else(|| format!("cargo metadata: `{what}` is not an array"))?
        .iter()
        .map(|v| {
            v.as_str()
                .map(str::to_string)
                .ok_or_else(|| format!("cargo metadata: non-string entry in `{what}`"))
        })
        .collect()
}

fn parse_dep(dep: &Value) -> Result<DeclaredDep, String> {
    let kind = match dep.get("kind") {
        Some(Value::Null) => DepKind::Normal,
        Some(Value::String(k)) if k == "dev" => DepKind::Dev,
        Some(Value::String(k)) if k == "build" => DepKind::Build,
        other => return Err(format!("cargo metadata: unknown dependency kind {other:?}")),
    };
    let optional = dep
        .get("optional")
        .and_then(Value::as_bool)
        .ok_or("cargo metadata: dependency without `optional`")?;
    let features = read_string_list(
        dep.get("features")
            .ok_or("cargo metadata: dependency without `features`")?,
        "dependencies[].features",
    )?;
    let rename = match dep.get("rename") {
        Some(Value::Null) => None,
        Some(Value::String(local)) => Some(local.clone()),
        other => {
            return Err(format!(
                "cargo metadata: unexpected dependency rename {other:?}"
            ));
        }
    };
    Ok(DeclaredDep {
        name: read_str(dep, "name")?,
        rename,
        kind,
        optional,
        features,
    })
}

fn parse_members(metadata: &Value) -> Result<Vec<Member>, String> {
    let mut members = Vec::new();
    for package in read_array(metadata, "packages")? {
        let deps = read_array(package, "dependencies")?
            .iter()
            .map(parse_dep)
            .collect::<Result<Vec<_>, _>>()?;
        let mut features = BTreeMap::new();
        let table = package
            .get("features")
            .and_then(Value::as_object)
            .ok_or("cargo metadata: package without `features` object")?;
        for (feature, entries) in table {
            features.insert(feature.clone(), read_string_list(entries, "features")?);
        }
        members.push(Member {
            name: read_str(package, "name")?,
            deps,
            features,
        });
    }
    Ok(members)
}

fn parse_resolved_features(metadata: &Value) -> Result<Vec<(String, Vec<String>)>, String> {
    let mut names = BTreeMap::new();
    for package in read_array(metadata, "packages")? {
        names.insert(read_str(package, "id")?, read_str(package, "name")?);
    }
    let resolve = metadata
        .get("resolve")
        .ok_or("cargo metadata: missing `resolve` (was --no-deps passed?)")?;
    let mut out = Vec::new();
    for node in read_array(resolve, "nodes")? {
        let id = read_str(node, "id")?;
        let name = names
            .get(&id)
            .ok_or_else(|| format!("cargo metadata: resolve node {id} has no package"))?;
        let features = read_string_list(
            node.get("features")
                .ok_or("cargo metadata: node without `features`")?,
            "resolve.nodes[].features",
        )?;
        out.push((name.clone(), features));
    }
    Ok(out)
}

fn read_lock_package_names() -> Result<Vec<String>, String> {
    let lock_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("Cargo.lock");
    let text = std::fs::read_to_string(&lock_path)
        .map_err(|e| format!("read {}: {e}", lock_path.display()))?;
    let table: toml::Table = text
        .parse()
        .map_err(|e| format!("parse {}: {e}", lock_path.display()))?;
    let packages = table
        .get("package")
        .and_then(toml::Value::as_array)
        .ok_or("Cargo.lock: no [[package]] array")?;
    packages
        .iter()
        .map(|p| {
            p.get("name")
                .and_then(toml::Value::as_str)
                .map(str::to_string)
                .ok_or_else(|| "Cargo.lock: [[package]] without name".to_string())
        })
        .collect()
}

fn render(violations: &[Violation]) -> String {
    violations
        .iter()
        .map(|v| format!("[{}] {}", v.rule, v.detail))
        .collect::<Vec<_>>()
        .join("\n")
}

// ---------------------------------------------------------------------------------------------
// Workspace checks
// ---------------------------------------------------------------------------------------------

#[test]
fn workspace_dependencies_follow_architecture_rules() -> Result<(), String> {
    let members = parse_members(&read_cargo_metadata(&["--no-deps"])?)?;
    let violations = evaluate_dependency_rules(&members);
    assert!(
        violations.is_empty(),
        "ARCHITECTURE.md §1-4 dependency violations:\n{}",
        render(&violations)
    );
    Ok(())
}

#[test]
fn cargo_lock_has_no_signing_crates() -> Result<(), String> {
    let names = read_lock_package_names()?;
    assert!(
        names.len() > 1,
        "Cargo.lock lists too few packages: {}",
        names.len()
    );
    let violations = evaluate_lock_packages(&names);
    assert!(
        violations.is_empty(),
        "signing crates in Cargo.lock:\n{}",
        render(&violations)
    );
    Ok(())
}

#[test]
fn resolved_serde_json_keeps_sorted_maps() -> Result<(), String> {
    for extra in [&[][..], &["--features", "crypto-runtime/live"][..]] {
        let resolved = parse_resolved_features(&read_cargo_metadata(extra)?)?;
        assert!(
            resolved.iter().any(|(name, _)| name == "serde_json"),
            "serde_json missing from the resolved graph ({extra:?})"
        );
        let violations = evaluate_resolved_features(&resolved);
        assert!(
            violations.is_empty(),
            "resolved features {extra:?}:\n{}",
            render(&violations)
        );
    }
    Ok(())
}

// ---------------------------------------------------------------------------------------------
// Negative cases for the pure rule functions
// ---------------------------------------------------------------------------------------------

fn dep(name: &str) -> DeclaredDep {
    DeclaredDep {
        name: name.to_string(),
        rename: None,
        kind: DepKind::Normal,
        optional: false,
        features: Vec::new(),
    }
}

fn member(name: &str, deps: Vec<DeclaredDep>) -> Member {
    Member {
        name: name.to_string(),
        deps,
        features: BTreeMap::from([("default".to_string(), Vec::new())]),
    }
}

fn optional_dep(name: &str) -> DeclaredDep {
    DeclaredDep {
        optional: true,
        ..dep(name)
    }
}

/// A graph that satisfies every rule; negative cases mutate one member of it.
fn compliant_graph() -> Vec<Member> {
    let mut runtime = member(
        "crypto-runtime",
        vec![
            dep("crypto-shadow"),
            dep("crypto-store"),
            optional_dep("reqwest"),
            optional_dep("tokio-tungstenite"),
        ],
    );
    runtime.features.insert(
        "live".to_string(),
        vec![
            "dep:reqwest".to_string(),
            "dep:tokio-tungstenite".to_string(),
        ],
    );
    let mut store = member(
        "crypto-store",
        vec![
            dep("crypto-domain"),
            dep("arrow"),
            optional_dep("datafusion"),
        ],
    );
    store
        .features
        .insert("sql".to_string(), vec!["dep:datafusion".to_string()]);
    vec![
        member("crypto-domain", vec![dep("serde_json"), dep("sha2")]),
        member("crypto-data", vec![dep("crypto-domain")]),
        member("crypto-map", vec![dep("crypto-domain"), dep("crypto-data")]),
        member(
            "crypto-scenario",
            vec![dep("crypto-domain"), dep("crypto-map")],
        ),
        member(
            "crypto-campaign",
            vec![dep("crypto-domain"), dep("crypto-scenario")],
        ),
        member(
            "crypto-shadow",
            vec![dep("crypto-domain"), dep("crypto-campaign")],
        ),
        store,
        runtime,
        member("crypto-surface", vec![dep("crypto-domain"), dep("axum")]),
        member("crypto-py", vec![dep("crypto-campaign"), dep("pyo3")]),
    ]
}

fn with_extra_dep(mut graph: Vec<Member>, owner: &str, extra: DeclaredDep) -> Vec<Member> {
    for m in &mut graph {
        if m.name == owner {
            m.deps.push(extra.clone());
        }
    }
    graph
}

fn has(violations: &[Violation], rule: &str, detail_part: &str) -> bool {
    violations
        .iter()
        .any(|v| v.rule == rule && v.detail.contains(detail_part))
}

#[test]
fn negative_compliant_graph_has_no_violations() {
    let violations = evaluate_dependency_rules(&compliant_graph());
    assert!(violations.is_empty(), "{}", render(&violations));
}

#[test]
fn negative_kernel_io_and_layer_deps_are_rejected() {
    for (owner, forbidden) in [
        ("crypto-data", "arrow"),
        ("crypto-data", "parquet"),
        ("crypto-data", "reqwest"),
        ("crypto-data", "tokio"),
        ("crypto-data", "crypto-store"),
        ("crypto-map", "arrow-ipc"),
        ("crypto-map", "crypto-surface"),
        ("crypto-scenario", "rusqlite"),
        ("crypto-scenario", "crypto-py"),
        ("crypto-campaign", "datafusion-common"),
        ("crypto-shadow", "crypto-runtime"),
        ("crypto-shadow", "tungstenite"),
        ("crypto-domain", "tokio-util"),
        ("crypto-domain", "ureq"),
        ("crypto-data", "mio"),
        ("crypto-map", "socket2"),
        ("crypto-campaign", "libc"),
        ("crypto-shadow", "hyper"),
        ("crypto-data", "crypto-extra"),
    ] {
        let graph = with_extra_dep(compliant_graph(), owner, dep(forbidden));
        let violations = evaluate_dependency_rules(&graph);
        assert!(
            has(
                &violations,
                "kernel-dep-not-allowlisted",
                &format!("{owner} -> {forbidden}")
            ),
            "{owner} -> {forbidden} not rejected:\n{}",
            render(&violations)
        );
    }
}

#[test]
fn negative_kernel_allowlist_boundary() {
    for owner in KERNEL_CHAIN {
        for (allowed, only) in KERNEL_EXTERNAL_ALLOWLIST {
            let graph = with_extra_dep(compliant_graph(), owner, dep(allowed));
            let violations = evaluate_dependency_rules(&graph);
            let expect_violation = only.is_some_and(|o| o != *owner);
            assert_eq!(
                has(
                    &violations,
                    "kernel-dep-not-allowlisted",
                    &format!("{owner} -> {allowed}")
                ),
                expect_violation,
                "{owner} -> {allowed}:\n{}",
                render(&violations)
            );
        }
    }
    let toml_in_data = with_extra_dep(compliant_graph(), "crypto-data", dep("toml"));
    assert!(has(
        &evaluate_dependency_rules(&toml_in_data),
        "kernel-dep-not-allowlisted",
        "crypto-data -> toml"
    ));
}

#[test]
fn negative_kernel_dev_dependency_is_checked_too() {
    for name in ["crypto-store", "tempfile"] {
        let dev = DeclaredDep {
            kind: DepKind::Dev,
            ..dep(name)
        };
        let violations =
            evaluate_dependency_rules(&with_extra_dep(compliant_graph(), "crypto-map", dev));
        assert!(has(
            &violations,
            "kernel-dep-not-allowlisted",
            &format!("crypto-map -> {name} (Dev)")
        ));
    }
}

#[test]
fn negative_store_depends_only_on_domain_among_members() {
    for (member_dep, kind) in [
        ("crypto-data", DepKind::Normal),
        ("crypto-map", DepKind::Normal),
        ("crypto-shadow", DepKind::Dev),
        ("crypto-runtime", DepKind::Build),
    ] {
        let extra = DeclaredDep {
            kind,
            ..dep(member_dep)
        };
        let graph = with_extra_dep(compliant_graph(), STORE_CRATE, extra);
        assert!(has(
            &evaluate_dependency_rules(&graph),
            "store-member-dep",
            &format!("crypto-store -> {member_dep} ({kind:?})")
        ));
    }
    let external = with_extra_dep(compliant_graph(), STORE_CRATE, dep("external-disk-crate"));
    let violations = evaluate_dependency_rules(&external);
    assert!(violations.is_empty(), "{}", render(&violations));
}

#[test]
fn negative_unexpected_member_is_reported() {
    let mut graph = compliant_graph();
    graph.push(member("crypto-extra", vec![dep("crypto-domain")]));
    assert!(has(
        &evaluate_dependency_rules(&graph),
        "unexpected-member",
        "crypto-extra"
    ));
}

fn set_features(graph: &mut [Member], owner: &str, feature: &str, entries: &[&str]) {
    for m in graph.iter_mut().filter(|m| m.name == owner) {
        m.features.insert(
            feature.to_string(),
            entries.iter().map(|e| (*e).to_string()).collect(),
        );
    }
}

fn request_store_features(graph: &mut [Member], features: &[&str]) {
    for m in graph.iter_mut().filter(|m| m.name == "crypto-runtime") {
        for d in m.deps.iter_mut().filter(|d| d.name == STORE_CRATE) {
            d.features = features.iter().map(|f| (*f).to_string()).collect();
        }
    }
}

#[test]
fn negative_member_cannot_switch_on_optional_only_features() {
    let mut declared = compliant_graph();
    request_store_features(&mut declared, &["sql"]);
    assert!(has(
        &evaluate_dependency_rules(&declared),
        "member-enables-optional-feature",
        "crypto-runtime -> crypto-store/sql enables datafusion"
    ));

    let mut alias = compliant_graph();
    set_features(&mut alias, STORE_CRATE, "query", &["sql"]);
    request_store_features(&mut alias, &["query"]);
    assert!(has(
        &evaluate_dependency_rules(&alias),
        "member-enables-optional-feature",
        "crypto-runtime -> crypto-store/query enables datafusion"
    ));

    for entry in ["crypto-store/sql", "crypto-store?/sql"] {
        let mut forwarded = compliant_graph();
        set_features(&mut forwarded, "crypto-runtime", "research", &[entry]);
        assert!(has(
            &evaluate_dependency_rules(&forwarded),
            "member-enables-optional-feature",
            "crypto-runtime -> crypto-store/sql"
        ));
    }

    let mut renamed = compliant_graph();
    for m in renamed.iter_mut().filter(|m| m.name == "crypto-runtime") {
        for d in m.deps.iter_mut().filter(|d| d.name == STORE_CRATE) {
            d.rename = Some("lake".to_string());
        }
    }
    set_features(&mut renamed, "crypto-runtime", "research", &["lake/sql"]);
    assert!(has(
        &evaluate_dependency_rules(&renamed),
        "member-enables-optional-feature",
        "crypto-runtime -> crypto-store/sql"
    ));

    let mut live = compliant_graph();
    live.push(member(
        "crypto-extra",
        vec![DeclaredDep {
            features: vec!["live".to_string()],
            ..dep("crypto-runtime")
        }],
    ));
    assert!(has(
        &evaluate_dependency_rules(&live),
        "member-enables-optional-feature",
        "crypto-extra -> crypto-runtime/live enables reqwest, tokio-tungstenite"
    ));
}

#[test]
fn negative_member_feature_without_optional_dep_is_allowed() {
    let mut graph = compliant_graph();
    set_features(&mut graph, STORE_CRATE, "fmt", &[]);
    request_store_features(&mut graph, &["fmt"]);
    set_features(
        &mut graph,
        "crypto-runtime",
        "research",
        &["crypto-store/fmt"],
    );
    let violations = evaluate_dependency_rules(&graph);
    assert!(violations.is_empty(), "{}", render(&violations));
}

#[test]
fn negative_kernel_back_reference_and_skip_edge_are_rejected() {
    let back = with_extra_dep(compliant_graph(), "crypto-scenario", dep("crypto-campaign"));
    assert!(has(
        &evaluate_dependency_rules(&back),
        "kernel-back-reference",
        "crypto-scenario -> crypto-campaign"
    ));
    let back_to_data = with_extra_dep(compliant_graph(), "crypto-domain", dep("crypto-data"));
    assert!(has(
        &evaluate_dependency_rules(&back_to_data),
        "kernel-back-reference",
        "crypto-domain -> crypto-data"
    ));
    let skip = with_extra_dep(compliant_graph(), "crypto-shadow", dep("crypto-map"));
    assert!(has(
        &evaluate_dependency_rules(&skip),
        "kernel-skip-edge",
        "crypto-shadow -> crypto-map"
    ));
}

#[test]
fn negative_surface_and_py_consumer_rules_are_enforced() {
    for forbidden in [
        "crypto-store",
        "crypto-campaign",
        "crypto-shadow",
        "crypto-runtime",
    ] {
        let graph = with_extra_dep(compliant_graph(), "crypto-surface", dep(forbidden));
        assert!(has(
            &evaluate_dependency_rules(&graph),
            "consumer-forbidden-dep",
            &format!("crypto-surface -> {forbidden}")
        ));
    }
    let graph = with_extra_dep(compliant_graph(), "crypto-py", dep("crypto-runtime"));
    assert!(has(
        &evaluate_dependency_rules(&graph),
        "consumer-forbidden-dep",
        "crypto-py -> crypto-runtime"
    ));
}

#[test]
fn negative_network_and_sql_deps_must_be_optional_and_owned() {
    let wrong_owner = with_extra_dep(compliant_graph(), "crypto-surface", dep("reqwest"));
    assert!(has(
        &evaluate_dependency_rules(&wrong_owner),
        "optional-only-wrong-owner",
        "crypto-surface -> reqwest"
    ));
    let sql_elsewhere = with_extra_dep(
        compliant_graph(),
        "crypto-runtime",
        optional_dep("datafusion"),
    );
    assert!(has(
        &evaluate_dependency_rules(&sql_elsewhere),
        "optional-only-wrong-owner",
        "crypto-runtime -> datafusion"
    ));

    let mut not_optional = compliant_graph();
    for m in &mut not_optional {
        if m.name == "crypto-runtime" {
            for d in &mut m.deps {
                if d.name == "reqwest" {
                    d.optional = false;
                }
            }
        }
    }
    assert!(has(
        &evaluate_dependency_rules(&not_optional),
        "optional-only-not-optional",
        "crypto-runtime -> reqwest"
    ));

    let mut on_by_default = compliant_graph();
    for m in &mut on_by_default {
        if m.name == "crypto-runtime" {
            m.features
                .insert("default".to_string(), vec!["live".to_string()]);
        }
        if m.name == "crypto-store" {
            m.features.insert("sql".to_string(), Vec::new());
        }
    }
    let violations = evaluate_dependency_rules(&on_by_default);
    assert!(has(
        &violations,
        "optional-only-on-by-default",
        "crypto-runtime -> reqwest"
    ));
    assert!(has(
        &violations,
        "optional-only-on-by-default",
        "crypto-runtime -> tokio-tungstenite"
    ));
    assert!(has(
        &violations,
        "optional-only-not-behind-feature",
        "crypto-store -> datafusion"
    ));
}

#[test]
fn negative_forbidden_direct_deps_are_rejected_in_every_member_and_kind() {
    for forbidden in FORBIDDEN_EVERYWHERE {
        let dev = DeclaredDep {
            kind: DepKind::Dev,
            ..dep(forbidden)
        };
        let graph = with_extra_dep(compliant_graph(), "crypto-runtime", dev);
        assert!(has(
            &evaluate_dependency_rules(&graph),
            "forbidden-direct-dep",
            &format!("crypto-runtime -> {forbidden}")
        ));
    }
    let build = DeclaredDep {
        kind: DepKind::Build,
        ..dep("rand")
    };
    let graph = with_extra_dep(compliant_graph(), "crypto-shadow", build);
    assert!(has(
        &evaluate_dependency_rules(&graph),
        "forbidden-direct-dep",
        "crypto-shadow -> rand (Build)"
    ));
}

#[test]
fn negative_serde_json_preserve_order_is_rejected() {
    let declared = DeclaredDep {
        features: vec!["preserve_order".to_string()],
        ..dep("serde_json")
    };
    let graph = with_extra_dep(compliant_graph(), "crypto-store", declared);
    assert!(has(
        &evaluate_dependency_rules(&graph),
        "serde-json-preserve-order",
        "crypto-store -> serde_json"
    ));
    let resolved = vec![(
        "serde_json".to_string(),
        vec!["std".to_string(), "preserve_order".to_string()],
    )];
    assert_eq!(evaluate_resolved_features(&resolved).len(), 1);
    let sorted = vec![("serde_json".to_string(), vec!["std".to_string()])];
    assert!(evaluate_resolved_features(&sorted).is_empty());
}

#[test]
fn negative_missing_member_is_reported() {
    let graph: Vec<Member> = compliant_graph()
        .into_iter()
        .filter(|m| m.name != "crypto-scenario")
        .collect();
    assert!(has(
        &evaluate_dependency_rules(&graph),
        "missing-member",
        "crypto-scenario"
    ));
}

#[test]
fn negative_lock_signing_crates_are_rejected() {
    let names: Vec<String> = [
        "serde",
        "hmac",
        "ed25519",
        "signature",
        "ring",
        "openssl-probe",
        "openssl",
        "p256",
        "k256",
        "ecdsa",
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    let violations = evaluate_lock_packages(&names);
    let flagged: Vec<&str> = violations.iter().map(|v| v.detail.as_str()).collect();
    assert_eq!(
        flagged,
        vec![
            "hmac",
            "ed25519",
            "signature",
            "openssl",
            "p256",
            "k256",
            "ecdsa"
        ]
    );
}
