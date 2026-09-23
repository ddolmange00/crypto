//! Architecture tripwire (AGENTS.md §1·§2, ARCHITECTURE.md §0): this workspace must never contain
//! authenticated order / signature / private-endpoint capability. The test scans every `.rs` and
//! `.toml` file under the workspace root (excluding `target/` and this file) for forbidden tokens.
use std::fs;
use std::path::{Path, PathBuf};

const FORBIDDEN: &[&str] = &[
    "/fapi/v1/order",
    "/fapi/v1/batchOrders",
    "/fapi/v1/allOpenOrders",
    "/fapi/v1/leverage",
    "/fapi/v1/marginType",
    "/fapi/v2/account",
    "/fapi/v2/balance",
    "/fapi/v1/listenKey",
    "/api/v3/order",
    "/api/v3/account",
    "X-MBX-APIKEY",
    "api_secret",
    "apiSecret",
    "&signature=",
    "hmac_sha256",
    "HmacSha256",
    "private/",
];

fn workspace_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("crate lives one level below the workspace root")
        .to_path_buf()
}

fn collect(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            if path.file_name().is_some_and(|n| n == "target" || n == ".git") {
                continue;
            }
            collect(&path, out);
        } else if path
            .extension()
            .is_some_and(|e| e == "rs" || e == "toml")
        {
            out.push(path);
        }
    }
}

#[test]
fn workspace_has_no_private_endpoint_or_signing_tokens() {
    let mut files = Vec::new();
    collect(&workspace_root(), &mut files);
    assert!(!files.is_empty(), "no source files found under the workspace root");
    let mut hits = Vec::new();
    for file in files {
        if file.file_name().is_some_and(|n| n == "no_private_capability.rs") {
            continue;
        }
        let text = fs::read_to_string(&file).unwrap_or_default();
        for token in FORBIDDEN {
            if text.contains(token) {
                hits.push(format!("{} contains `{}`", file.display(), token));
            }
        }
    }
    assert!(
        hits.is_empty(),
        "forbidden private/order capability tokens found:\n{}",
        hits.join("\n")
    );
}
