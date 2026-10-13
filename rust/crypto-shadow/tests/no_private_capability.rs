//! Architecture tripwire (AGENTS.md §1·§2, ARCHITECTURE.md §0 · §7-3, PLAN I20-c C10-09): the v3
//! tree must never contain authenticated order / signature / private-endpoint capability.
//!
//! Scope (repo-relative): `rust/`, `python/`, `strategies/`, `config/v3/`, `ui/desk/`; files with
//! an extension in `SCANNED_EXTENSIONS` (code, config, notebooks, shell scripts and lock files such
//! as `python/uv.lock`); directories named in `SKIPPED_DIRS` (build output, virtualenvs,
//! node_modules, dist, caches) are not entered; `UNSCANNED_FILES` lists the files left out on
//! purpose, each with its reason. `rust/` must exist and every `REQUIRED_FILES` entry must be in
//! scope; the other roots are scanned once they exist. Symlinks and junctions are never followed
//! and never skipped silently: any link in scope fails the scan. Any read failure (directory,
//! entry, non-UTF-8 file) fails. Comments and strings are scanned too: a forbidden token anywhere
//! in these files is a hit.
use std::path::{Path, PathBuf};

const SCAN_ROOTS: &[&str] = &["rust", "python", "strategies", "config/v3", "ui/desk"];
const REQUIRED_ROOT: &str = "rust";
const SCANNED_EXTENSIONS: &[&str] = &[
    "rs", "toml", "json", "py", "ipynb", "ts", "tsx", "js", "jsx", "mjs", "cjs", "svelte", "yaml",
    "yml", "sh", "ps1", "lock",
];
const SKIPPED_DIRS: &[&str] = &[
    "target",
    ".git",
    "node_modules",
    "dist",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
];
/// Files in scope that are deliberately not token-scanned: (repo-relative path, reason).
const UNSCANNED_FILES: &[(&str, &str)] = &[(
    "rust/Cargo.lock",
    "rust/crypto-runtime/tests/arch_deps.rs `cargo_lock_has_no_signing_crates` parses it and \
     matches exact package names; substring tokens would repeat that check and can hit sha256 \
     checksums by chance (hex digits spell `ed25519`)",
)];
/// Files that must be in the scan scope: losing one means a root or file moved out of sight.
const REQUIRED_FILES: &[&str] = &[
    "rust/Cargo.toml",
    "rust/crypto-shadow/src/lib.rs",
    "rust/crypto-runtime/Cargo.toml",
    "python/pyproject.toml",
    "config/v3/storage_policy.toml",
    SELF_PATH,
];

/// Case-sensitive tokens: signed/private REST paths (TRADE and USER_DATA), WS-API order methods,
/// signing code in Rust, Python and JavaScript.
const EXACT_TOKENS: &[&str] = &[
    "/fapi/v1/order",
    "/fapi/v1/batchOrders",
    "/fapi/v1/allOpenOrders",
    "/fapi/v1/openOrder",
    "/fapi/v1/allOrders",
    "/fapi/v1/forceOrders",
    "/fapi/v1/countdownCancelAll",
    "/fapi/v1/leverage",
    "/fapi/v1/leverageBracket",
    "/fapi/v1/adlQuantile",
    "/fapi/v1/marginType",
    "/fapi/v1/positionMargin",
    "/fapi/v1/positionSide",
    "/fapi/v1/multiAssetsMargin",
    "/fapi/v1/userTrades",
    "/fapi/v1/income",
    "/fapi/v1/commissionRate",
    "/fapi/v1/account",
    "/fapi/v2/account",
    "/fapi/v2/balance",
    "/fapi/v2/positionRisk",
    "/fapi/v3/",
    "/api/v3/order",
    "/api/v3/openOrders",
    "/api/v3/account",
    "/sapi/",
    "/dapi/",
    "/papi/",
    "ws-fapi",
    "ws-api.binance",
    "order.place",
    "order.cancel",
    "order.modify",
    "session.logon",
    "\"signature\"",
    "'signature'",
    "hmac_sha256",
    "HmacSha256",
    "Hmac<",
    "hmac::",
    "ring::hmac",
    "aws_lc_rs::hmac",
    "ring::signature",
    "import hmac",
    "from hmac import",
    "hmac.new(",
    "hmac.digest(",
    "hmac.HMAC(",
    "createHmac(",
    "subtle.sign(",
    "private/",
    // Hyperliquid (PLAN I38-b: only the read-only `POST /info` is allowed): the order path and its
    // EIP-712 signing helpers (official SDK names).
    "hyperliquid.xyz/exchange",
    "\"/exchange\"",
    "sign_l1_action",
    "signL1Action",
    "sign_user_signed_action",
    "eth_account",
    "signTypedData",
    // Bybit v5 (PLAN I38-e: only `/v5/market/open-interest` and `/v5/market/funding/history` are allowed): the
    // order, position and account/asset namespaces. (Deribit's private namespace is already covered by the
    // generic `private/` token above.)
    "/v5/order/",
    "/v5/position/",
    "/v5/account/",
    "/v5/asset/",
    // OKX v5 (PLAN I38-e: only `/api/v5/public/open-interest` and `/api/v5/public/funding-rate-history` are
    // allowed): the trade, account and asset namespaces.
    "/api/v5/trade/",
    "/api/v5/account/",
    "/api/v5/asset/",
    // Coinbase Exchange (PLAN I38-e: only `/products/*/ticker` and `/products/*/candles` are allowed): the order
    // and account namespaces. `/orders` and `/fills` are not listed here — legitimate unrelated repo strings
    // (Kalshi's own guard-test fixture `/portfolio/orders`; `maintain_plan.rs`'s fixture path
    // `.../job-1/fills.arrows`) contain the same substrings; Coinbase's signing headers below already gate its
    // private surface.
    "/accounts",
    "/withdrawals",
];

/// Case-insensitive tokens (written in lower case).
const CASE_INSENSITIVE_TOKENS: &[&str] = &[
    "listenkey",
    "recvwindow",
    "x-mbx-apikey",
    "signature=",
    "api_secret",
    "apisecret",
    "ed25519",
    "testnet",
    "privatekey",
    "private_key",
    "eip712",
    "secp256k1",
    "agentaddress",
    // Signing/auth headers of the PLAN I38-e venues (Bybit, OKX, Coinbase Exchange); Deribit's private surface
    // uses OAuth-style bearer tokens already covered by the generic `private/` token above.
    "x-bapi-sign",
    "x-bapi-api-key",
    "ok-access-sign",
    "ok-access-passphrase",
    "ok-access-key",
    "cb-access-sign",
    "cb-access-passphrase",
    "cb-access-key",
];

/// Exchange order libraries, matched as whole words in the lower-cased line with `_` read as `-`
/// (PyPI treats `binance_connector` and `binance-connector` as one package). Word characters are
/// ASCII letters and digits, so `ccxt.binanceusdm()` and `"ccxt>=4"` hit and base64 runs do not.
const PACKAGE_TOKENS: &[&str] = &[
    "ccxt",
    "python-binance",
    "binance-connector",
    "binance-futures-connector",
    "hyperliquid-python-sdk",
    "eth-account",
];

/// This file defines every token, so it is exempt from all of them.
const SELF_PATH: &str = "rust/crypto-shadow/tests/no_private_capability.rs";
/// Files that must name specific tokens to forbid them elsewhere: (repo-relative path, tokens).
/// arch_deps.rs lists the signing crates (`ed25519-dalek`, `"signature"`) it bans from Cargo.lock;
/// live_context.rs lists the Hyperliquid order path and signing field it bans from `src/live`; the PLAN I38-e
/// Python guard tests list the private/order path or method of the venue they refuse (module docs of
/// `crypto_etl.sources.{deribit,bybit,okx,coinbase,binance_public}`), the same role `test_kalshi_guard.py`'s own
/// `/portfolio/orders` fixture plays without needing an exemption (it happens not to collide with a global token).
const TOKEN_EXEMPTIONS: &[(&str, &[&str])] = &[
    (
        "rust/crypto-runtime/tests/arch_deps.rs",
        &["ed25519", "\"signature\""],
    ),
    (
        "rust/crypto-runtime/tests/live_context.rs",
        &["\"/exchange\"", "\"signature\""],
    ),
    ("python/tests/test_deribit_guard.py", &["private/"]),
    (
        "python/tests/test_bybit_guard.py",
        &["/v5/order/", "/v5/position/", "/v5/account/", "/v5/asset/"],
    ),
    (
        "python/tests/test_okx_guard.py",
        // `/api/v5/account/...` and `/api/v5/asset/...` also contain the Bybit-shaped substrings
        // `/v5/account/` and `/v5/asset/` (both are global tokens too).
        &[
            "/api/v5/trade/",
            "/api/v5/account/",
            "/api/v5/asset/",
            "/v5/account/",
            "/v5/asset/",
        ],
    ),
    (
        "python/tests/test_coinbase_guard.py",
        &["/accounts", "/withdrawals"],
    ),
    // I47 public-data sources (PLAN I47 A5·A7·A8): the guard tests feed `/accounts` as a path that must be refused.
    ("python/tests/test_alternative_me_guard.py", &["/accounts"]),
    ("python/tests/test_defillama_guard.py", &["/accounts"]),
    ("python/tests/test_cftc_guard.py", &["/accounts"]),
    (
        "python/tests/test_binance_public_guard.py",
        &[
            "/api/v3/order",
            "/api/v3/account",
            "/fapi/v1/order",
            "/fapi/v2/account",
            "/fapi/v1/leverage",
        ],
    ),
    // The desk browser QA harness refuses any request whose path names a private/order namespace
    // (its `/listenKey` alternative is part of that deny pattern, line 53), the same guard role as
    // the Python guard tests above.
    ("ui/desk/scripts/native-browser-qa.mjs", &["listenkey"]),
];

#[derive(Debug, Clone, PartialEq, Eq)]
struct Hit {
    line: usize,
    token: &'static str,
}

/// Whether `token` occurs in `text` with no ASCII letter or digit right before or after it.
fn contains_word(text: &str, token: &str) -> bool {
    text.match_indices(token).any(|(at, _)| {
        let before = text[..at].chars().next_back();
        let after = text[at + token.len()..].chars().next();
        !before.is_some_and(|c| c.is_ascii_alphanumeric())
            && !after.is_some_and(|c| c.is_ascii_alphanumeric())
    })
}

/// Every forbidden token occurrence in `text`, one hit per (line, token).
fn find_capability_tokens(text: &str) -> Vec<Hit> {
    let mut hits = Vec::new();
    for (index, line) in text.lines().enumerate() {
        let line_no = index + 1;
        let lower = line.to_lowercase();
        let package_text = lower.replace('_', "-");
        for token in EXACT_TOKENS {
            if line.contains(token) {
                hits.push(Hit {
                    line: line_no,
                    token,
                });
            }
        }
        for token in CASE_INSENSITIVE_TOKENS {
            if lower.contains(token) {
                hits.push(Hit {
                    line: line_no,
                    token,
                });
            }
        }
        for token in PACKAGE_TOKENS {
            if contains_word(&package_text, token) {
                hits.push(Hit {
                    line: line_no,
                    token,
                });
            }
        }
    }
    hits
}

/// Whether `token` is allowed in the file at repo-relative `rel_path`.
fn is_exempt(rel_path: &str, token: &str) -> bool {
    rel_path == SELF_PATH
        || TOKEN_EXEMPTIONS
            .iter()
            .any(|(path, tokens)| *path == rel_path && tokens.contains(&token))
}

fn repo_root() -> Result<PathBuf, String> {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(2)
        .map(Path::to_path_buf)
        .ok_or_else(|| "crypto-shadow must live at <repo>/rust/crypto-shadow".to_string())
}

fn relative(root: &Path, path: &Path) -> Result<String, String> {
    let rel = path
        .strip_prefix(root)
        .map_err(|e| format!("{} outside {}: {e}", path.display(), root.display()))?;
    let parts: Vec<String> = rel
        .components()
        .map(|c| c.as_os_str().to_string_lossy().into_owned())
        .collect();
    Ok(parts.join("/"))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum EntryKind {
    Dir,
    File,
    /// Symlink or junction, as reported without following it (`DirEntry::file_type`,
    /// `symlink_metadata`); Windows reports junctions as symlinks too.
    Link,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum EntryAction {
    Descend,
    /// A `SKIPPED_DIRS` name: not entered.
    Skip,
    Scan,
    /// A file whose extension is not scanned, or an `UNSCANNED_FILES` entry.
    Ignore,
    /// A link: its target can lie outside the tree, so it is reported and fails the scan.
    ReportLink,
}

/// What the walk does with the entry at repo-relative `rel_path`.
fn evaluate_entry(rel_path: &str, kind: EntryKind) -> EntryAction {
    let name = rel_path.rsplit('/').next().unwrap_or(rel_path);
    if kind != EntryKind::File && SKIPPED_DIRS.contains(&name) {
        return EntryAction::Skip;
    }
    match kind {
        EntryKind::Dir => EntryAction::Descend,
        EntryKind::Link => EntryAction::ReportLink,
        EntryKind::File if UNSCANNED_FILES.iter().any(|(path, _)| *path == rel_path) => {
            EntryAction::Ignore
        }
        EntryKind::File => {
            let scanned = Path::new(name)
                .extension()
                .is_some_and(|e| SCANNED_EXTENSIONS.iter().any(|x| e == *x));
            if scanned {
                EntryAction::Scan
            } else {
                EntryAction::Ignore
            }
        }
    }
}

#[derive(Debug, Default)]
struct Scope {
    /// (path, repo-relative path) of every file to scan.
    files: Vec<(PathBuf, String)>,
    /// Repo-relative paths of the symlinks / junctions met during the walk.
    links: Vec<String>,
}

fn read_entry_kind(file_type: std::fs::FileType) -> EntryKind {
    if file_type.is_symlink() {
        EntryKind::Link
    } else if file_type.is_dir() {
        EntryKind::Dir
    } else {
        EntryKind::File
    }
}

fn collect(root: &Path, dir: &Path, scope: &mut Scope) -> Result<(), String> {
    let entries = std::fs::read_dir(dir).map_err(|e| format!("read_dir {}: {e}", dir.display()))?;
    for entry in entries {
        let entry = entry.map_err(|e| format!("read_dir entry in {}: {e}", dir.display()))?;
        let path = entry.path();
        let file_type = entry
            .file_type()
            .map_err(|e| format!("file_type {}: {e}", path.display()))?;
        let rel = relative(root, &path)?;
        match evaluate_entry(&rel, read_entry_kind(file_type)) {
            EntryAction::Descend => collect(root, &path, scope)?,
            EntryAction::Scan => scope.files.push((path, rel)),
            EntryAction::ReportLink => scope.links.push(rel),
            EntryAction::Skip | EntryAction::Ignore => {}
        }
    }
    Ok(())
}

/// Files and links in scope; roots other than `rust/` are skipped only when they do not exist.
fn collect_scope(root: &Path) -> Result<Scope, String> {
    let mut scope = Scope::default();
    for scan_root in SCAN_ROOTS {
        let dir = root.join(scan_root);
        match std::fs::symlink_metadata(&dir) {
            Ok(meta) if meta.file_type().is_symlink() => scope.links.push((*scan_root).to_string()),
            Ok(meta) if meta.is_dir() => collect(root, &dir, &mut scope)?,
            Ok(_) => return Err(format!("{} is not a directory", dir.display())),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound && *scan_root != REQUIRED_ROOT => {}
            Err(e) => return Err(format!("metadata {}: {e}", dir.display())),
        }
    }
    Ok(scope)
}

#[test]
fn workspace_has_no_private_endpoint_or_signing_tokens() -> Result<(), String> {
    let root = repo_root()?;
    let scope = collect_scope(&root)?;
    assert!(
        scope.links.is_empty(),
        "symlinks/junctions in the scan scope are not followed; replace them with real \
         directories or files:\n{}",
        scope.links.join("\n")
    );
    let rel_paths: Vec<&str> = scope.files.iter().map(|(_, rel)| rel.as_str()).collect();
    for required in REQUIRED_FILES {
        assert!(rel_paths.contains(required), "scan scope lost {required}");
    }
    for (path, _) in TOKEN_EXEMPTIONS {
        assert!(
            rel_paths.contains(path),
            "stale exemption: {path} is not in the scan scope"
        );
    }
    for (path, _) in UNSCANNED_FILES {
        let meta = std::fs::metadata(root.join(path))
            .map_err(|e| format!("stale exclusion {path}: {e}"))?;
        assert!(meta.is_file(), "exclusion {path} is not a file");
    }
    let mut report = Vec::new();
    for (file, rel) in &scope.files {
        let text =
            std::fs::read_to_string(file).map_err(|e| format!("read {}: {e}", file.display()))?;
        for hit in find_capability_tokens(&text) {
            if !is_exempt(rel, hit.token) {
                report.push(format!("{rel}:{} contains `{}`", hit.line, hit.token));
            }
        }
    }
    assert!(
        report.is_empty(),
        "forbidden private/order capability tokens found:\n{}",
        report.join("\n")
    );
    Ok(())
}

#[test]
fn negative_private_paths_and_signing_code_are_found() {
    let cases: &[(&str, &str)] = &[
        ("POST /fapi/v1/order?symbol=BTCUSDT", "/fapi/v1/order"),
        (
            "url = BASE + '/fapi/v2/positionRisk'",
            "/fapi/v2/positionRisk",
        ),
        ("GET /fapi/v3/account", "/fapi/v3/"),
        (
            "GET /fapi/v1/allOrders?symbol=BTCUSDT",
            "/fapi/v1/allOrders",
        ),
        ("GET /fapi/v1/forceOrders", "/fapi/v1/forceOrders"),
        (
            "POST https://api.hyperliquid.xyz/exchange",
            "hyperliquid.xyz/exchange",
        ),
        ("url = BASE + \"/exchange\"", "\"/exchange\""),
        ("signed = sign_l1_action(wallet, action)", "sign_l1_action"),
        ("from eth_account import Account", "eth_account"),
        ("GET /fapi/v1/account", "/fapi/v1/account"),
        ("GET /fapi/v2/account", "/fapi/v2/account"),
        ("GET /fapi/v1/leverageBracket", "/fapi/v1/leverageBracket"),
        ("GET /fapi/v1/adlQuantile", "/fapi/v1/adlQuantile"),
        ("wss://ws-fapi.binance.com/ws-fapi/v1", "ws-fapi"),
        ("{\"method\": \"order.place\"}", "order.place"),
        ("{\"method\": \"session.logon\"}", "session.logon"),
        ("params[\"signature\"] = sig", "\"signature\""),
        ("params['signature'] = sig", "'signature'"),
        ("body = {'signature': sig}", "'signature'"),
        ("type HmacSha = Hmac<Sha256>;", "Hmac<"),
        ("use ring::signature::Ed25519KeyPair;", "ring::signature"),
        ("GET /sapi/v1/capital/config/getall", "/sapi/"),
        ("import hmac, hashlib", "import hmac"),
        ("from hmac import new as mac", "from hmac import"),
        ("sig = hmac.new(secret, query, hashlib.sha256)", "hmac.new("),
        ("sig = hmac.digest(secret, query, 'sha256')", "hmac.digest("),
        ("mac = hmac.HMAC(secret, query, 'sha256')", "hmac.HMAC("),
        (
            "const sig = crypto.createHmac('sha256', key)",
            "createHmac(",
        ),
        (
            "await crypto.subtle.sign('HMAC', key, data)",
            "subtle.sign(",
        ),
        (
            "POST https://www.deribit.com/api/v2/private/buy",
            "private/",
        ),
        ("POST /v5/order/create", "/v5/order/"),
        ("POST /v5/position/set-leverage", "/v5/position/"),
        ("GET /v5/account/wallet-balance", "/v5/account/"),
        ("POST /api/v5/trade/order", "/api/v5/trade/"),
        ("GET /api/v5/account/balance", "/api/v5/account/"),
        ("POST /api/v5/asset/withdrawal", "/api/v5/asset/"),
        ("GET /accounts/{account_id}", "/accounts"),
        ("POST /withdrawals/crypto", "/withdrawals"),
    ];
    for (line, expected) in cases {
        let hits = find_capability_tokens(line);
        assert!(
            hits.iter().any(|h| h.token == *expected),
            "`{line}` should hit `{expected}`, got {hits:?}"
        );
    }
}

#[test]
fn negative_case_insensitive_tokens_are_found() {
    let cases: &[(&str, &str)] = &[
        ("headers['X-MBX-APIKEY'] = key", "x-mbx-apikey"),
        ("POST /fapi/v1/listenKey", "listenkey"),
        ("LISTEN_KEY_URL = '/fapi/v1/ListenKey'", "listenkey"),
        ("query += '&recvWindow=5000'", "recvwindow"),
        ("query += '&Signature=abc'", "signature="),
        ("BINANCE_API_SECRET = env()", "api_secret"),
        ("let apiSecret = x;", "apisecret"),
        ("use ed25519_dalek::SigningKey;", "ed25519"),
        ("BASE = 'https://testnet.binancefuture.com'", "testnet"),
        (
            "let wallet = LocalWallet::from(PrivateKey::new());",
            "privatekey",
        ),
        ("HL_PRIVATE_KEY = env()", "private_key"),
        ("domain = build_eip712_domain()", "eip712"),
        ("use k256::ecdsa::Secp256k1;", "secp256k1"),
        ("headers['X-BAPI-SIGN'] = sig", "x-bapi-sign"),
        ("headers['X-BAPI-API-KEY'] = key", "x-bapi-api-key"),
        ("headers['OK-ACCESS-SIGN'] = sig", "ok-access-sign"),
        (
            "headers['OK-ACCESS-PASSPHRASE'] = pw",
            "ok-access-passphrase",
        ),
        ("headers['OK-ACCESS-KEY'] = key", "ok-access-key"),
        ("headers['CB-ACCESS-SIGN'] = sig", "cb-access-sign"),
        (
            "headers['CB-ACCESS-PASSPHRASE'] = pw",
            "cb-access-passphrase",
        ),
        ("headers['CB-ACCESS-KEY'] = key", "cb-access-key"),
    ];
    for (line, expected) in cases {
        let hits = find_capability_tokens(line);
        assert!(
            hits.iter().any(|h| h.token == *expected),
            "`{line}` should hit `{expected}`, got {hits:?}"
        );
    }
}

#[test]
fn negative_order_library_names_are_found() {
    let cases: &[(&str, &str)] = &[
        ("dependencies = [\"ccxt>=4.3\"]", "ccxt"),
        ("import ccxt", "ccxt"),
        ("exchange = ccxt.binanceusdm()", "ccxt"),
        ("CCXT_VERSION = 4", "ccxt"),
        ("python-binance==1.0.19", "python-binance"),
        ("from python_binance import x", "python-binance"),
        ("name = \"binance-connector\"", "binance-connector"),
        ("Binance_Connector>=3", "binance-connector"),
        (
            "binance-futures-connector = \"4.1\"",
            "binance-futures-connector",
        ),
        (
            "\"binance_futures_connector\",",
            "binance-futures-connector",
        ),
    ];
    for (line, expected) in cases {
        let hits = find_capability_tokens(line);
        assert!(
            hits.iter().any(|h| h.token == *expected),
            "`{line}` should hit `{expected}`, got {hits:?}"
        );
    }
    for line in [
        "wss://fstream.binance.com/stream?streams=btcusdt@depth",
        "from crypto_etl.binance_public import read_klines",
        "let accxt = occxtz;",
        "iVBORw0KGgoAAAANSUhEUgccxtQAAAAEAAAAB",
    ] {
        let hits = find_capability_tokens(line);
        assert!(hits.is_empty(), "`{line}` flagged: {hits:?}");
    }
}

#[test]
fn negative_public_market_data_endpoints_are_not_flagged() {
    for line in [
        "GET /fapi/v1/klines?symbol=BTCUSDT&interval=1m",
        "GET /fapi/v1/depth?symbol=ETHUSDT&limit=1000",
        "GET /fapi/v1/premiumIndex",
        "GET /fapi/v1/premiumIndexKlines?symbol=BTCUSDT&interval=1m",
        "GET /fapi/v1/fundingRate",
        "GET /fapi/v1/openInterest?symbol=BTCUSDT",
        "GET /futures/data/openInterestHist",
        "GET /fapi/v1/markPriceKlines?symbol=BTCUSDT&interval=1m",
        "GET /fapi/v1/aggTrades?symbol=BTCUSDT",
        "GET /fapi/v1/exchangeInfo",
        "POST https://api.hyperliquid.xyz/info {\"type\":\"metaAndAssetCtxs\"}",
        "GET /futures/data/globalLongShortAccountRatio?symbol=BTCUSDT&period=5m",
        "wss://fstream.binance.com/stream?streams=btcusdt@bookTicker",
        "let order_book = OrderBook::default();",
        "let signature_hash = canonical_hash(&card);",
        // PLAN I38-e public endpoints (module docs of `crypto_etl.sources.{deribit,bybit,okx,coinbase}`).
        "GET https://www.deribit.com/api/v2/public/get_volatility_index_data?currency=BTC",
        "GET https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=BTC&kind=option",
        "GET https://www.deribit.com/api/v2/public/get_instruments?currency=BTC&kind=option",
        "GET /v5/market/open-interest?category=linear&symbol=BTCUSDT",
        "GET /v5/market/funding/history?category=linear&symbol=BTCUSDT",
        "GET /api/v5/public/open-interest?instType=SWAP&instId=BTC-USDT-SWAP",
        "GET /api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP",
        "GET https://api.exchange.coinbase.com/products/BTC-USD/ticker",
        "GET https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=300",
    ] {
        let hits = find_capability_tokens(line);
        assert!(hits.is_empty(), "`{line}` flagged: {hits:?}");
    }
}

#[test]
fn negative_exemptions_are_file_and_token_scoped() {
    assert!(is_exempt(SELF_PATH, "/fapi/v1/order"));
    assert!(is_exempt(
        "rust/crypto-runtime/tests/arch_deps.rs",
        "ed25519"
    ));
    assert!(!is_exempt(
        "rust/crypto-runtime/tests/arch_deps.rs",
        "listenkey"
    ));
    assert!(!is_exempt("rust/crypto-runtime/src/lib.rs", "ed25519"));
    let hits = find_capability_tokens("line one\nx-mbx-apikey on line two");
    assert_eq!(
        hits,
        vec![Hit {
            line: 2,
            token: "x-mbx-apikey"
        }]
    );
}

#[test]
fn negative_walk_reports_links_and_scans_new_extensions() {
    let cases: &[(&str, EntryKind, EntryAction)] = &[
        ("python/.venv", EntryKind::Dir, EntryAction::Skip),
        ("ui/desk/node_modules", EntryKind::Link, EntryAction::Skip),
        ("python/crypto_etl", EntryKind::Dir, EntryAction::Descend),
        (
            "python/crypto_etl",
            EntryKind::Link,
            EntryAction::ReportLink,
        ),
        (
            "rust/crypto-shadow/src/lib.rs",
            EntryKind::Link,
            EntryAction::ReportLink,
        ),
        ("rust/Cargo.lock", EntryKind::File, EntryAction::Ignore),
        (
            "python/vendored/Cargo.lock",
            EntryKind::File,
            EntryAction::Scan,
        ),
        ("python/uv.lock", EntryKind::File, EntryAction::Scan),
        ("ui/desk/src/App.tsx", EntryKind::File, EntryAction::Scan),
        ("ui/desk/src/Panel.jsx", EntryKind::File, EntryAction::Scan),
        (
            "ui/desk/vite.config.mjs",
            EntryKind::File,
            EntryAction::Scan,
        ),
        ("ui/desk/tool.cjs", EntryKind::File, EntryAction::Scan),
        ("config/v3/ci.yaml", EntryKind::File, EntryAction::Scan),
        ("config/v3/ci.yml", EntryKind::File, EntryAction::Scan),
        ("python/scripts/run.sh", EntryKind::File, EntryAction::Scan),
        ("python/scripts/run.ps1", EntryKind::File, EntryAction::Scan),
        (
            "python/notebooks/probe.ipynb",
            EntryKind::File,
            EntryAction::Scan,
        ),
        ("rust/README.md", EntryKind::File, EntryAction::Ignore),
        (
            "python/.python-version",
            EntryKind::File,
            EntryAction::Ignore,
        ),
    ];
    for (rel_path, kind, expected) in cases {
        assert_eq!(
            evaluate_entry(rel_path, *kind),
            *expected,
            "{rel_path} ({kind:?})"
        );
    }
}
