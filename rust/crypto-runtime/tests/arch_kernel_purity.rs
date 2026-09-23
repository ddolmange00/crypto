//! Kernel purity source scan (ARCHITECTURE.md §1-4 · §5-3 · §5-4 · §5-9 · §7-3, PLAN I20-c C10-10).
//!
//! Second line of defence next to the per-crate `clippy.toml` (disallowed-methods/types): clippy
//! resolves paths semantically, this scan catches what clippy cannot express (module imports such
//! as `std::fs`, `sort_unstable*` spelled through UFCS, crate names in `protection.rs`, ledger path
//! strings in crypto-surface).
//!
//! Scan rules:
//! * Kernel crates (`KERNEL_CRATES`): every `src/**/*.rs` file, with comments, string literals and
//!   char literals blanked out and all whitespace removed (so a token split over lines still
//!   matches), must not contain `KERNEL_TOKENS` or a transcendental call (`.ln(` / `::ln(` … over
//!   `TRANSCENDENTAL_FNS`). No `std::{…}` group import may name an item of
//!   `KERNEL_FORBIDDEN_STD_GROUP_ITEMS`; `as <ident>` renames are dropped before whitespace is
//!   removed, so `std::{fs as disk}` still reads `fs`. `std` must always be followed by `::`
//!   (`use std as s;` would hide `s::fs`).
//! * `crypto-shadow/src/protection.rs` and `crypto-shadow/src/protection/**` (if present): no
//!   `crypto_campaign` / `crypto_scenario` / `crypto_map` in code (protection is a pure function of
//!   domain contract objects, §1-3).
//! * `crypto-surface/src/**/*.rs`: comments blanked, string literals kept; no ledger path or SQLite
//!   read-write flag.
//! * Every kernel crate carries a `clippy.toml` with the required disallowed paths
//!   (`REQUIRED_DISALLOWED_METHODS` + `FLOAT_TYPES` × `TRANSCENDENTAL_FNS`,
//!   `REQUIRED_DISALLOWED_TYPES`).
//! * Any file or directory read failure is a test failure; unterminated comments/literals too.
use std::path::{Path, PathBuf};

const KERNEL_CRATES: &[&str] = &[
    "crypto-domain",
    "crypto-data",
    "crypto-map",
    "crypto-scenario",
    "crypto-campaign",
    "crypto-shadow",
];

/// Forbidden in kernel code (comments/literals excluded, whitespace-insensitive).
const KERNEL_TOKENS: &[&str] = &[
    "SystemTime::now",
    "Instant::now",
    "Utc::now",
    "Local::now",
    "thread::spawn",
    "std::fs",
    "std::net",
    "std::thread",
    "std::process",
    "std::env",
    "std::*",
    "HashMap",
    "HashSet",
    "sort_unstable",
    "select_nth_unstable",
];

/// §5-4 allows only `+ − × ÷ sqrt abs min max floor ceil round_ties_even` in features: every
/// libm-backed std float method (exponentials, logarithms, powers, roots other than sqrt, hypot,
/// trigonometric and hyperbolic functions) plus `mul_add`. Matched as `.name(` and `::name(`;
/// each name is also a required `f64::name` / `f32::name` clippy entry. `gamma`, `ln_gamma`, `erf`
/// and `erfc` are unstable library features (E0658) on the pinned stable toolchain.
const TRANSCENDENTAL_FNS: &[&str] = &[
    "exp", "exp2", "exp_m1", "ln", "ln_1p", "log", "log2", "log10", "powf", "powi", "cbrt",
    "hypot", "sin", "cos", "tan", "sin_cos", "asin", "acos", "atan", "atan2", "sinh", "cosh",
    "tanh", "asinh", "acosh", "atanh", "mul_add",
];
const FLOAT_TYPES: &[&str] = &["f64", "f32"];

/// Items a kernel crate may not name in a `use std::{…}` group: IO / thread / process / env
/// modules, `self` (std itself under a rename) and `*` (every std module at once).
const KERNEL_FORBIDDEN_STD_GROUP_ITEMS: &[&str] =
    &["fs", "net", "thread", "process", "env", "self", "*"];

const PROTECTION_FORBIDDEN: &[&str] = &["crypto_campaign", "crypto_scenario", "crypto_map"];

/// crypto-surface never names the ledger or opens SQLite read-write (§1-4 last row, §3-2 a).
const SURFACE_FORBIDDEN: &[&str] = &["ledger.sqlite3", "SQLITE_OPEN_READ_WRITE"];

/// Non-float entries every kernel `clippy.toml` must carry (twins of `KERNEL_TOKENS`, §1-4); the
/// float entries are `FLOAT_TYPES` × `TRANSCENDENTAL_FNS` (`build_required_methods`).
const REQUIRED_DISALLOWED_METHODS: &[&str] = &[
    "std::time::SystemTime::now",
    "std::time::Instant::now",
    "chrono::Utc::now",
    "chrono::Local::now",
    "std::thread::spawn",
    "std::thread::scope",
    "slice::sort_unstable",
    "slice::sort_unstable_by",
    "slice::sort_unstable_by_key",
    "slice::select_nth_unstable",
    "slice::select_nth_unstable_by",
    "slice::select_nth_unstable_by_key",
];
const REQUIRED_DISALLOWED_TYPES: &[&str] = &[
    "std::collections::HashMap",
    "std::collections::HashSet",
    "std::fs::File",
    "std::fs::OpenOptions",
    "std::net::TcpStream",
    "std::net::TcpListener",
    "std::net::UdpSocket",
    "std::process::Command",
    "std::thread::Builder",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Mask {
    /// Blank comments only; string/char literal contents stay visible.
    Comments,
    /// Blank comments, string literals and char literals.
    CommentsAndLiterals,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Hit {
    line: usize,
    token: String,
}

fn is_ident_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

fn blank(out: &mut Vec<char>, c: char) {
    out.push(if c == '\n' { '\n' } else { ' ' });
}

/// Copy `src` with comments (and optionally literals) replaced by spaces; newlines are kept so
/// line numbers survive. Handles nested block comments, escapes, raw strings `r#"…"#` (also
/// `br`/`cr`), char literals vs lifetimes. Unterminated comment/literal = error.
fn build_masked_source(src: &str, mask: Mask) -> Result<String, String> {
    let chars: Vec<char> = src.chars().collect();
    let mut out: Vec<char> = Vec::with_capacity(chars.len());
    let blank_literals = mask == Mask::CommentsAndLiterals;
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        let next = chars.get(i + 1).copied();
        if c == '/' && next == Some('/') {
            while i < chars.len() && chars[i] != '\n' {
                blank(&mut out, chars[i]);
                i += 1;
            }
            continue;
        }
        if c == '/' && next == Some('*') {
            let start = i;
            let mut depth = 0usize;
            loop {
                if i >= chars.len() {
                    return Err(format!("unterminated block comment at char {start}"));
                }
                if chars[i] == '/' && chars.get(i + 1) == Some(&'*') {
                    depth += 1;
                    blank(&mut out, chars[i]);
                    blank(&mut out, chars[i + 1]);
                    i += 2;
                } else if chars[i] == '*' && chars.get(i + 1) == Some(&'/') {
                    depth -= 1;
                    blank(&mut out, chars[i]);
                    blank(&mut out, chars[i + 1]);
                    i += 2;
                    if depth == 0 {
                        break;
                    }
                } else {
                    blank(&mut out, chars[i]);
                    i += 1;
                }
            }
            continue;
        }
        if let Some(hashes) = raw_string_hashes(&chars, i) {
            // `r`, then `hashes` × '#', then '"'.
            let start = i;
            let open_len = 1 + hashes + 1;
            for &ch in &chars[i..i + open_len] {
                out.push(ch);
            }
            i += open_len;
            loop {
                if i >= chars.len() {
                    return Err(format!("unterminated raw string at char {start}"));
                }
                if chars[i] == '"' && (1..=hashes).all(|k| chars.get(i + k) == Some(&'#')) {
                    for &ch in &chars[i..i + 1 + hashes] {
                        out.push(ch);
                    }
                    i += 1 + hashes;
                    break;
                }
                push_literal(&mut out, chars[i], blank_literals);
                i += 1;
            }
            continue;
        }
        if c == '"' {
            let start = i;
            out.push(c);
            i += 1;
            loop {
                if i >= chars.len() {
                    return Err(format!("unterminated string literal at char {start}"));
                }
                if chars[i] == '\\' {
                    push_literal(&mut out, chars[i], blank_literals);
                    if let Some(&escaped) = chars.get(i + 1) {
                        push_literal(&mut out, escaped, blank_literals);
                    }
                    i += 2;
                    continue;
                }
                if chars[i] == '"' {
                    out.push('"');
                    i += 1;
                    break;
                }
                push_literal(&mut out, chars[i], blank_literals);
                i += 1;
            }
            continue;
        }
        if c == '\''
            && let Some(len) = char_literal_len(&chars, i)
        {
            out.push('\'');
            for &ch in &chars[i + 1..i + len - 1] {
                push_literal(&mut out, ch, blank_literals);
            }
            out.push('\'');
            i += len;
            continue;
        }
        out.push(c);
        i += 1;
    }
    Ok(out.into_iter().collect())
}

fn push_literal(out: &mut Vec<char>, c: char, blank_literals: bool) {
    if blank_literals {
        blank(out, c);
    } else {
        out.push(c);
    }
}

/// At `chars[i] == 'r'` starting a raw string (`r"`, `r#"`, `br"`, `cr#"` …): number of `#`.
/// `r#ident` (raw identifier) and identifiers ending in `r` are not raw strings.
fn raw_string_hashes(chars: &[char], i: usize) -> Option<usize> {
    if chars.get(i) != Some(&'r') {
        return None;
    }
    let before = if i == 0 {
        None
    } else {
        chars.get(i - 1).copied()
    };
    let prefix_ok = match before {
        None => true,
        Some('b') | Some('c') => i < 2 || !is_ident_char(chars[i - 2]),
        Some(p) => !is_ident_char(p),
    };
    if !prefix_ok {
        return None;
    }
    let mut hashes = 0;
    while chars.get(i + 1 + hashes) == Some(&'#') {
        hashes += 1;
    }
    (chars.get(i + 1 + hashes) == Some(&'"')).then_some(hashes)
}

/// At `chars[i] == '\''`: total length of a char literal (`'x'`, `'\n'`, `'\u{..}'`), or `None`
/// for a lifetime / loop label.
fn char_literal_len(chars: &[char], i: usize) -> Option<usize> {
    match chars.get(i + 1) {
        Some('\\') => {
            // Skip the escaped character itself so `'\''` closes on the second quote.
            let mut j = i + 3;
            while j < chars.len() && j < i + 12 {
                if chars[j] == '\'' {
                    return Some(j - i + 1);
                }
                j += 1;
            }
            None
        }
        Some(_) if chars.get(i + 2) == Some(&'\'') => Some(3),
        _ => None,
    }
}

fn compact_line(line: &str) -> String {
    line.chars().filter(|c| !c.is_whitespace()).collect()
}

/// Whitespace-free copy of `code` plus, for every byte of that copy, its 1-based source line.
fn build_compact_with_lines(code: &str) -> (String, Vec<usize>) {
    let mut compact = String::with_capacity(code.len());
    let mut lines = Vec::with_capacity(code.len());
    let mut line = 1;
    for c in code.chars() {
        if c == '\n' {
            line += 1;
        }
        if c.is_whitespace() {
            continue;
        }
        compact.push(c);
        lines.extend(std::iter::repeat_n(line, c.len_utf8()));
    }
    (compact, lines)
}

/// Copy of masked code with every `as <ident>` rename blanked (`fs as disk` → `fs`), newlines
/// kept. Must run before whitespace removal, which would glue `fs as disk` into `fsasdisk`. Casts
/// (`x as u8`) lose their target type too; only the std group scan reads this copy.
fn build_unrenamed_source(masked: &str) -> String {
    let chars: Vec<char> = masked.chars().collect();
    let mut out: Vec<char> = Vec::with_capacity(chars.len());
    let mut i = 0;
    while i < chars.len() {
        let word_start = i == 0 || !is_ident_char(chars[i - 1]);
        let is_as = word_start
            && chars[i] == 'a'
            && chars.get(i + 1) == Some(&'s')
            && chars.get(i + 2).is_some_and(|c| c.is_whitespace());
        if !is_as {
            out.push(chars[i]);
            i += 1;
            continue;
        }
        let mut end = i + 2;
        while end < chars.len() && chars[end].is_whitespace() {
            end += 1;
        }
        while end < chars.len() && is_ident_char(chars[end]) {
            end += 1;
        }
        for &ch in &chars[i..end] {
            blank(&mut out, ch);
        }
        i = end;
    }
    out.into_iter().collect()
}

/// Items named at the top level of every `std::{…}` group of whitespace-free code, each with the
/// byte offset of its group (nested groups flattened to their first path segment, e.g.
/// `std::{fs, io::{Read}}` → `fs`, `io`).
fn read_std_group_items(compact: &str) -> Vec<(usize, String)> {
    let mut items = Vec::new();
    let mut offset = 0;
    while let Some(pos) = compact[offset..].find("std::{") {
        let group_at = offset + pos;
        let group_start = group_at + "std::{".len();
        let mut depth = 1usize;
        let mut item = String::new();
        let mut end = group_start;
        for (index, ch) in compact[group_start..].char_indices() {
            end = group_start + index + ch.len_utf8();
            match ch {
                '{' => depth += 1,
                '}' => {
                    depth -= 1;
                    if depth == 0 {
                        break;
                    }
                }
                ',' if depth == 1 => {
                    items.push((group_at, first_segment(&item)));
                    item.clear();
                }
                _ if depth == 1 => item.push(ch),
                _ => {}
            }
        }
        if !item.is_empty() {
            items.push((group_at, first_segment(&item)));
        }
        offset = end;
    }
    items.retain(|(_, s)| !s.is_empty());
    items
}

fn first_segment(path: &str) -> String {
    path.split("::").next().unwrap_or_default().to_string()
}

/// Every `std` word not followed by `::` (`use std as s;`, `extern crate std as s;`): a renamed
/// std root reaches `s::fs` without the `std::fs` spelling the token scan looks for.
fn find_bare_std(masked: &str) -> Vec<Hit> {
    let chars: Vec<char> = masked.chars().collect();
    let mut hits = Vec::new();
    let mut line = 1;
    for (i, &c) in chars.iter().enumerate() {
        if c == '\n' {
            line += 1;
            continue;
        }
        let is_word = chars[i..].starts_with(&['s', 't', 'd'])
            && (i == 0 || !is_ident_char(chars[i - 1]))
            && !chars.get(i + 3).is_some_and(|c| is_ident_char(*c));
        if !is_word {
            continue;
        }
        let next: String = chars[i + 3..]
            .iter()
            .filter(|c| !c.is_whitespace())
            .take(2)
            .collect();
        if next != "::" {
            hits.push(Hit {
                line,
                token: "std without ::".to_string(),
            });
        }
    }
    hits
}

fn find_compact_matches(compact: &str, lines: &[usize], needle: &str, hits: &mut Vec<Hit>) {
    for (at, _) in compact.match_indices(needle) {
        hits.push(Hit {
            line: lines[at],
            token: needle.to_string(),
        });
    }
}

/// Kernel rule over one source file (already masked with `Mask::CommentsAndLiterals`).
fn find_kernel_violations(masked: &str) -> Vec<Hit> {
    let mut hits = Vec::new();
    let (compact, lines) = build_compact_with_lines(masked);
    for token in KERNEL_TOKENS {
        find_compact_matches(&compact, &lines, token, &mut hits);
    }
    for name in TRANSCENDENTAL_FNS {
        for call in [format!(".{name}("), format!("::{name}(")] {
            find_compact_matches(&compact, &lines, &call, &mut hits);
        }
    }
    let (unrenamed, unrenamed_lines) = build_compact_with_lines(&build_unrenamed_source(masked));
    for (at, item) in read_std_group_items(&unrenamed) {
        if KERNEL_FORBIDDEN_STD_GROUP_ITEMS.contains(&item.as_str()) {
            hits.push(Hit {
                line: unrenamed_lines[at],
                token: format!("std::{{{item}}} group import"),
            });
        }
    }
    hits.extend(find_bare_std(masked));
    hits
}

/// Plain substring rule per line (used for protection.rs and crypto-surface).
fn find_token_lines(masked: &str, tokens: &[&str]) -> Vec<Hit> {
    let mut hits = Vec::new();
    for (index, line) in masked.lines().enumerate() {
        let compact = compact_line(line);
        for token in tokens {
            if compact.contains(token) {
                hits.push(Hit {
                    line: index + 1,
                    token: (*token).to_string(),
                });
            }
        }
    }
    hits
}

// ---------------------------------------------------------------------------------------------
// File system
// ---------------------------------------------------------------------------------------------

fn workspace_root() -> Result<PathBuf, String> {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(Path::to_path_buf)
        .ok_or_else(|| "crypto-runtime has no parent directory".to_string())
}

fn collect_rs_files(dir: &Path, out: &mut Vec<PathBuf>) -> Result<(), String> {
    let entries = std::fs::read_dir(dir).map_err(|e| format!("read_dir {}: {e}", dir.display()))?;
    for entry in entries {
        let entry = entry.map_err(|e| format!("read_dir entry in {}: {e}", dir.display()))?;
        let path = entry.path();
        let file_type = entry
            .file_type()
            .map_err(|e| format!("file_type {}: {e}", path.display()))?;
        if file_type.is_dir() {
            collect_rs_files(&path, out)?;
        } else if path.extension().is_some_and(|e| e == "rs") {
            out.push(path);
        }
    }
    Ok(())
}

/// `Some(is_dir)` if `path` exists, `None` if it does not; any other IO error is a failure.
fn read_path_kind(path: &Path) -> Result<Option<bool>, String> {
    match std::fs::metadata(path) {
        Ok(meta) => Ok(Some(meta.is_dir())),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!("metadata {}: {e}", path.display())),
    }
}

fn read_masked(path: &Path, mask: Mask) -> Result<String, String> {
    let text =
        std::fs::read_to_string(path).map_err(|e| format!("read {}: {e}", path.display()))?;
    build_masked_source(&text, mask).map_err(|e| format!("{}: {e}", path.display()))
}

fn render(path: &Path, hits: &[Hit]) -> Vec<String> {
    hits.iter()
        .map(|h| format!("{}:{} `{}`", path.display(), h.line, h.token))
        .collect()
}

// ---------------------------------------------------------------------------------------------
// Workspace checks
// ---------------------------------------------------------------------------------------------

#[test]
fn kernel_sources_have_no_forbidden_symbols() -> Result<(), String> {
    let root = workspace_root()?;
    let mut report = Vec::new();
    let mut scanned = 0usize;
    for krate in KERNEL_CRATES {
        let mut files = Vec::new();
        collect_rs_files(&root.join(krate).join("src"), &mut files)?;
        if files.is_empty() {
            return Err(format!("{krate}/src has no .rs files"));
        }
        for file in files {
            let masked = read_masked(&file, Mask::CommentsAndLiterals)?;
            report.extend(render(&file, &find_kernel_violations(&masked)));
            scanned += 1;
        }
    }
    assert!(scanned >= KERNEL_CRATES.len());
    assert!(
        report.is_empty(),
        "kernel purity violations (ARCHITECTURE.md §1-4):\n{}",
        report.join("\n")
    );
    Ok(())
}

#[test]
fn shadow_protection_does_not_use_campaign_scenario_or_map() -> Result<(), String> {
    let src = workspace_root()?.join("crypto-shadow").join("src");
    let mut files = Vec::new();
    let single = src.join("protection.rs");
    if read_path_kind(&single)? == Some(false) {
        files.push(single);
    }
    let dir = src.join("protection");
    if read_path_kind(&dir)? == Some(true) {
        collect_rs_files(&dir, &mut files)?;
    }
    let mut report = Vec::new();
    for file in &files {
        let masked = read_masked(file, Mask::CommentsAndLiterals)?;
        report.extend(render(
            file,
            &find_token_lines(&masked, PROTECTION_FORBIDDEN),
        ));
    }
    assert!(
        report.is_empty(),
        "protection must stay a pure function of domain objects:\n{}",
        report.join("\n")
    );
    Ok(())
}

#[test]
fn surface_never_names_ledger_or_opens_sqlite_read_write() -> Result<(), String> {
    let mut files = Vec::new();
    collect_rs_files(
        &workspace_root()?.join("crypto-surface").join("src"),
        &mut files,
    )?;
    if files.is_empty() {
        return Err("crypto-surface/src has no .rs files".to_string());
    }
    let mut report = Vec::new();
    for file in &files {
        let masked = read_masked(file, Mask::Comments)?;
        report.extend(render(file, &find_token_lines(&masked, SURFACE_FORBIDDEN)));
    }
    assert!(
        report.is_empty(),
        "crypto-surface has zero ledger/write authority:\n{}",
        report.join("\n")
    );
    Ok(())
}

fn read_clippy_paths(table: &toml::Table, key: &str) -> Result<Vec<String>, String> {
    let entries = table
        .get(key)
        .and_then(toml::Value::as_array)
        .ok_or_else(|| format!("missing `{key}` array"))?;
    entries
        .iter()
        .map(|entry| match entry {
            toml::Value::String(path) => Ok(path.clone()),
            toml::Value::Table(t) => t
                .get("path")
                .and_then(toml::Value::as_str)
                .map(str::to_string)
                .ok_or_else(|| format!("`{key}` entry without path")),
            other => Err(format!("`{key}` entry of unexpected type: {other:?}")),
        })
        .collect()
}

/// `REQUIRED_DISALLOWED_METHODS` plus `f64::name` / `f32::name` for every `TRANSCENDENTAL_FNS`.
fn build_required_methods() -> Vec<String> {
    let mut required: Vec<String> = REQUIRED_DISALLOWED_METHODS
        .iter()
        .map(|m| (*m).to_string())
        .collect();
    for ty in FLOAT_TYPES {
        for name in TRANSCENDENTAL_FNS {
            required.push(format!("{ty}::{name}"));
        }
    }
    required
}

/// Required disallowed paths missing from one kernel `clippy.toml` table.
fn evaluate_clippy_config(krate: &str, table: &toml::Table) -> Result<Vec<String>, String> {
    let methods = read_clippy_paths(table, "disallowed-methods")?;
    let types = read_clippy_paths(table, "disallowed-types")?;
    let mut report = Vec::new();
    for required in build_required_methods() {
        if !methods.contains(&required) {
            report.push(format!("{krate}/clippy.toml lacks method `{required}`"));
        }
    }
    for required in REQUIRED_DISALLOWED_TYPES {
        if !types.iter().any(|t| t == required) {
            report.push(format!("{krate}/clippy.toml lacks type `{required}`"));
        }
    }
    Ok(report)
}

#[test]
fn kernel_clippy_configs_carry_disallowed_lists() -> Result<(), String> {
    let root = workspace_root()?;
    let mut report = Vec::new();
    for krate in KERNEL_CRATES {
        let path = root.join(krate).join("clippy.toml");
        let text =
            std::fs::read_to_string(&path).map_err(|e| format!("read {}: {e}", path.display()))?;
        let table: toml::Table = text
            .parse()
            .map_err(|e| format!("parse {}: {e}", path.display()))?;
        report.extend(evaluate_clippy_config(krate, &table)?);
    }
    assert!(report.is_empty(), "{}", report.join("\n"));
    Ok(())
}

// ---------------------------------------------------------------------------------------------
// Negative cases for the pure scanners
// ---------------------------------------------------------------------------------------------

fn kernel_hits(src: &str) -> Result<Vec<String>, String> {
    let masked = build_masked_source(src, Mask::CommentsAndLiterals)?;
    Ok(find_kernel_violations(&masked)
        .into_iter()
        .map(|h| h.token)
        .collect())
}

#[test]
fn negative_kernel_tokens_in_code_are_found() -> Result<(), String> {
    let cases: &[(&str, &str)] = &[
        ("let t = std::time::SystemTime::now();", "SystemTime::now"),
        ("let t = Instant :: now();", "Instant::now"),
        ("let t = chrono::Utc::now();", "Utc::now"),
        ("std::thread::spawn(|| 1);", "thread::spawn"),
        ("let f = std::fs::read(p);", "std::fs"),
        ("let s = std::net::TcpStream::connect(a);", "std::net"),
        ("let m: HashMap<u8, u8> = x;", "HashMap"),
        ("let s: HashSet<u8> = x;", "HashSet"),
        ("v.sort_unstable_by_key(|x| *x);", "sort_unstable"),
        ("let y = x . ln ();", ".ln("),
        ("let y = f64::exp(x);", "::exp("),
        ("let y = x.powi(2);", ".powi("),
        ("let y = x.log10();", ".log10("),
        ("let y = a.mul_add(b, c);", ".mul_add("),
        ("let y = value\n    .sin();", ".sin("),
        ("let t = chrono::Local::now();", "Local::now"),
        ("let c = std::process::Command::new(x);", "std::process"),
        ("let v = std::env::var(k);", "std::env"),
        ("use std::*;", "std::*"),
        ("v.select_nth_unstable(3);", "select_nth_unstable"),
        ("let f = std::\n    fs::read(p);", "std::fs"),
        ("let t = SystemTime\n    ::now();", "SystemTime::now"),
    ];
    for (src, expected) in cases {
        let hits = kernel_hits(src)?;
        assert!(
            hits.iter().any(|h| h == expected),
            "`{src}` should hit `{expected}`, got {hits:?}"
        );
    }
    Ok(())
}

#[test]
fn negative_every_transcendental_call_is_found() -> Result<(), String> {
    for name in TRANSCENDENTAL_FNS {
        for (src, expected) in [
            (format!("let y = x.{name}(a);"), format!(".{name}(")),
            (format!("let y = f32::{name}(x);"), format!("::{name}(")),
        ] {
            let hits = kernel_hits(&src)?;
            assert!(
                hits.contains(&expected),
                "`{src}` should hit `{expected}`, got {hits:?}"
            );
        }
    }
    Ok(())
}

#[test]
fn negative_allowed_float_ops_and_lookalike_names_pass() -> Result<(), String> {
    let src = "let y = x.sqrt().abs().min(a).max(b).floor().ceil().round_ties_even();\n\
               let o = x.total_cmp(&y); let z = a * b + c / d - e;\n\
               let w = self.cost(q) + self.explain(q) + self.logic(q) + self.tangent(q);";
    let hits = kernel_hits(src)?;
    assert!(hits.is_empty(), "{hits:?}");
    Ok(())
}

#[test]
fn negative_std_group_imports_are_found() -> Result<(), String> {
    let cases: &[(&str, &str)] = &[
        ("use std::{\n    collections::BTreeMap,\n    fs,\n};", "fs"),
        ("use std::{io::{Read, Write}, net::TcpStream};", "net"),
        ("use std::{fs as disk};", "fs"),
        ("use std::{io, net as n};", "net"),
        (
            "use std::{\n    io,\n    net\n        as\n        n,\n};",
            "net",
        ),
        ("use std::{fs::{self as f, File}};", "fs"),
        ("use std::{fs as _};", "fs"),
        ("use std::{thread as t};", "thread"),
        ("use std::{env, cmp::Ordering};", "env"),
        ("use std::{process::Command as Cmd};", "process"),
        ("use std::{self as s};", "self"),
        ("use std::{*};", "*"),
    ];
    for (src, item) in cases {
        let expected = format!("std::{{{item}}} group import");
        let hits = kernel_hits(src)?;
        assert!(
            hits.contains(&expected),
            "`{src}` should hit `{expected}`, got {hits:?}"
        );
    }
    let masked = build_masked_source("\n\nuse std::{net as n};", Mask::CommentsAndLiterals)?;
    let lines: Vec<usize> = find_kernel_violations(&masked)
        .iter()
        .map(|h| h.line)
        .collect();
    assert_eq!(lines, vec![3]);
    for src in [
        "use std::{collections::BTreeMap, cmp::Ordering};",
        "use std::{cmp::Ordering as Order, collections::BTreeMap as Map};",
        "let y = x as u8; let z = y as f64;",
    ] {
        let hits = kernel_hits(src)?;
        assert!(hits.is_empty(), "`{src}` flagged: {hits:?}");
    }
    Ok(())
}

#[test]
fn negative_renamed_std_root_is_found() -> Result<(), String> {
    for src in [
        "use std as s;",
        "extern crate std as core2;",
        "use ::std as s;",
        "use std\n    as s;",
    ] {
        let hits = kernel_hits(src)?;
        assert!(
            hits.iter().any(|h| h == "std without ::"),
            "`{src}` should hit, got {hits:?}"
        );
    }
    for src in [
        "#![no_std]",
        "use ::std::collections::BTreeMap;",
        "let std_dev = 1; let n = std::cmp::max(std_dev, 2);",
        "let s = \"std as s\"; // std as comment",
    ] {
        let hits = kernel_hits(src)?;
        assert!(hits.is_empty(), "`{src}` flagged: {hits:?}");
    }
    Ok(())
}

/// A clippy.toml table holding every required path except `skip`.
fn build_clippy_table(skip: &str) -> Result<toml::Table, String> {
    let methods: Vec<String> = build_required_methods()
        .into_iter()
        .filter(|m| m != skip)
        .map(|m| format!("{{ path = \"{m}\", reason = \"r\" }}"))
        .collect();
    let types: Vec<String> = REQUIRED_DISALLOWED_TYPES
        .iter()
        .filter(|t| **t != skip)
        .map(|t| format!("\"{t}\""))
        .collect();
    format!(
        "disallowed-methods = [{}]\ndisallowed-types = [{}]\n",
        methods.join(", "),
        types.join(", ")
    )
    .parse()
    .map_err(|e| format!("synthetic clippy.toml: {e}"))
}

#[test]
fn negative_clippy_config_missing_entries_are_reported() -> Result<(), String> {
    let complete = evaluate_clippy_config("k", &build_clippy_table("")?)?;
    assert!(complete.is_empty(), "{complete:?}");
    for (missing, kind) in [
        ("slice::sort_unstable", "method"),
        ("slice::sort_unstable_by", "method"),
        ("slice::sort_unstable_by_key", "method"),
        ("f32::tanh", "method"),
        ("f64::atan2", "method"),
        ("chrono::Local::now", "method"),
        ("std::fs::File", "type"),
        ("std::net::UdpSocket", "type"),
    ] {
        let report = evaluate_clippy_config("k", &build_clippy_table(missing)?)?;
        assert_eq!(
            report,
            vec![format!("k/clippy.toml lacks {kind} `{missing}`")]
        );
    }
    Ok(())
}

#[test]
fn negative_comments_and_literals_do_not_count_in_kernel_scan() -> Result<(), String> {
    let src = r####"
//! HashMap is banned; see std::fs docs.
/// Instant::now is supplied by the scheduler.
/* outer /* nested HashSet */ still comment SystemTime::now */
let a = "HashMap and x.ln( in a string";
let b = r#"raw "std::net" string"#;
let c = br##"bytes "#HashSet"##;
let d = '"'; let e = '\''; let f = '\u{1F600}';
fn g<'a>(x: &'a str) -> &'a str { x }
let url = "http://example"; // tail comment Utc::now
"####;
    let hits = kernel_hits(src)?;
    assert!(hits.is_empty(), "{hits:?}");
    Ok(())
}

#[test]
fn negative_char_literal_does_not_hide_following_code() -> Result<(), String> {
    let hits = kernel_hits("let q = '\"'; let m: HashMap<u8, u8> = x;")?;
    assert!(hits.iter().any(|h| h == "HashMap"), "{hits:?}");
    let hits = kernel_hits("fn f<'a>(x: &'a u8) { let s: HashSet<u8> = y; }")?;
    assert!(hits.iter().any(|h| h == "HashSet"), "{hits:?}");
    Ok(())
}

#[test]
fn negative_unterminated_input_is_an_error() {
    assert!(build_masked_source("let s = \"open", Mask::CommentsAndLiterals).is_err());
    assert!(build_masked_source("/* open /* nested */", Mask::Comments).is_err());
    assert!(build_masked_source("let s = r#\"open\"", Mask::Comments).is_err());
}

#[test]
fn negative_protection_crate_use_is_found() -> Result<(), String> {
    let masked = build_masked_source(
        "// crypto_campaign is mentioned in a comment only\nuse crypto_scenario::Card;\n",
        Mask::CommentsAndLiterals,
    )?;
    let hits = find_token_lines(&masked, PROTECTION_FORBIDDEN);
    assert_eq!(
        hits,
        vec![Hit {
            line: 2,
            token: "crypto_scenario".to_string()
        }]
    );
    Ok(())
}

#[test]
fn negative_surface_ledger_string_is_found_but_comment_is_not() -> Result<(), String> {
    let masked = build_masked_source(
        "// never opens ledger.sqlite3\nlet p = \"data/runtime_v3/ledger.sqlite3\";\nlet f = OpenFlags::SQLITE_OPEN_READ_WRITE;\n",
        Mask::Comments,
    )?;
    let hits = find_token_lines(&masked, SURFACE_FORBIDDEN);
    let lines: Vec<usize> = hits.iter().map(|h| h.line).collect();
    assert_eq!(lines, vec![2, 3], "{hits:?}");
    Ok(())
}
