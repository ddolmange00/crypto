//! Holdout ledger loader and read guard (ARCHITECTURE.md §3-2 row d · §10-5, PLAN I22 C20-11,
//! STRATEGY.md T27′ · T123 · T134).
//!
//! **Loader** ([`HoldoutLedger::load`]) accepts `config/v3/holdout_ledger.jsonl` ([`LEDGER_PATH`])
//! exactly when `python/src/crypto_etl/holdout.py::verify_ledger_bytes` does, checking in the same
//! order and naming the same line and field:
//! 1. not empty, no CR byte, ends with `\n`; every line is canonical JSON (`crypto_domain::canonical`
//!    = `crypto_contracts.canon`) of an object with exactly the 13 row keys;
//! 2. `schema` = [`LEDGER_SCHEMA`], `seq` = the 1-based line number, `kind` ∈ {`BURNED`,
//!    `FINAL_LOCK`} — any other kind refuses the ledger (fail closed: an event of a newer writer is
//!    never read as absent), `id` and a FINAL_LOCK `unit` match `[A-Z0-9][A-Z0-9-]*`, a BURNED
//!    `unit` is null;
//! 3. `symbols` = distinct core codes in rank order; `window` = `{end_open, t0_us, t1_us}` with
//!    2009-01-01 ≤ t0_us < t1_us ≤ 2100-01-01 (µs, UTC), `end_open` (read as [t0_us, +∞)) only on
//!    BURNED rows; `identity` null or a non-empty object (`[a-z0-9_]+` keys, non-blank string or
//!    non-empty string-list values); `venue` ∈ {`*`, `binance_um`, `kraken`}; `reason` and
//!    `source` non-blank (Python `str.strip()`: Unicode White_Space plus U+001C..U+001F);
//! 4. `prev_sha256` = lowercase hex SHA-256 of the previous line without its `\n` (64 zeros on
//!    line 1); `created_at_us` in [2009-01-01, 2100-01-01) and never decreasing; ids unique;
//! 5. no FINAL_LOCK window overlaps a BURNED window of a shared symbol, whatever the venues (T134).
//!
//! A violation is [`HoldoutError::LedgerInvalid`]: the runtime refuses to boot (T123). Limit (as in
//! Python): the chain is anchored inside the file only — an edited last line that stays valid, or a
//! cut at a line boundary, still loads; its anchors are the seed's `last_sha256` and git history.
//!
//! **Read guard** ([`HoldoutLedger::validate_read`], C20-11 "잠금 창을 open 사건 없이 읽으면
//! 에러", T27′): a read of a symbol over [t0_us, t1_us) intersecting a FINAL_LOCK window of that
//! symbol is refused with the lock id, whatever the row's venue (the unit is (symbol, window):
//! STRATEGY.md "holdout 원장과 분류", plan C10-11). No open event kind exists yet (its writer is
//! the later `crypto-runtime holdout {open,freeze,declare-forward}`), so every intersection is
//! refused. BURNED windows are readable.
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::{encode_canonical, encode_hex};
use crypto_domain::symbol::Symbol;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

/// Row schema of every ledger line.
pub const LEDGER_SCHEMA: &str = "crypto.v3.holdout_ledger.v1";
/// Ledger location relative to the repository root (git-tracked, `.gitattributes` `-text`).
pub const LEDGER_PATH: &str = "config/v3/holdout_ledger.jsonl";

const KIND_BURNED: &str = "BURNED";
const KIND_FINAL_LOCK: &str = "FINAL_LOCK";
const VENUES: [&str; 3] = ["*", "binance_um", "kraken"];
/// `TIME_MIN_US` / `TIME_MAX_US` of the Python module: 2009-01-01T00:00:00Z and
/// 2100-01-01T00:00:00Z in µs since the UTC epoch.
const TIME_MIN_US: i64 = 1_230_768_000_000_000;
const TIME_MAX_US: i64 = 4_102_444_800_000_000;
#[rustfmt::skip]
const ROW_KEYS: [&str; 13] = [
    "created_at_us", "id", "identity", "kind", "prev_sha256", "reason", "schema", "seq", "source",
    "symbols", "unit", "venue", "window",
];
const WINDOW_KEYS: [&str; 3] = ["end_open", "t0_us", "t1_us"];

#[derive(Debug, thiserror::Error)]
pub enum HoldoutError {
    #[error("holdout ledger {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    /// The ledger breaks a loader rule (module docs): the runtime refuses to boot (T123).
    #[error("holdout ledger {path}: {reason}")]
    LedgerInvalid { path: PathBuf, reason: String },
    #[error("holdout read {symbol} [{t0_us}, {t1_us}): empty or reversed window")]
    ReadWindowInvalid {
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
    },
    #[error(
        "holdout read {symbol} [{t0_us}, {t1_us}) intersects FINAL_LOCK {lock_id} (unit {unit}, ledger line {line}, window [{lock_t0_us}, {lock_t1_us})), which has no open event (C20-11)"
    )]
    FinalLocked {
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
        lock_id: String,
        unit: String,
        line: usize,
        lock_t0_us: i64,
        lock_t1_us: i64,
    },
}

/// Counts of a loaded ledger (`LedgerSummary` of the Python module).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HoldoutSummary {
    pub rows: usize,
    pub final_locked: usize,
    pub burned: usize,
    /// Lowercase hex SHA-256 of the last line without its `\n` (the seed prints it as
    /// `last_sha256`).
    pub last_sha256: String,
}

impl HoldoutSummary {
    /// `chain=ok final_locked=<n> burned=<n>`, the line `crypto_etl holdout verify` prints.
    pub fn status_line(&self) -> String {
        format!(
            "chain=ok final_locked={} burned={}",
            self.final_locked, self.burned
        )
    }
}

/// A verified holdout ledger (module docs).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HoldoutLedger {
    rows: Vec<LedgerRow>,
    summary: HoldoutSummary,
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum RowKind {
    Burned,
    /// `unit` = the opening unit: every FINAL_LOCK row of a unit opens together.
    FinalLock {
        unit: String,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct LedgerRow {
    line: usize,
    id: String,
    kind: RowKind,
    symbols: Vec<Symbol>,
    t0_us: i64,
    t1_us: i64,
    /// BURNED only: the end is not confirmed yet, the window reads as [t0_us, +∞).
    end_open: bool,
    created_at_us: i64,
}

impl LedgerRow {
    /// End of the window; `None` = open (+∞).
    fn end_us(&self) -> Option<i64> {
        (!self.end_open).then_some(self.t1_us)
    }
}

impl HoldoutLedger {
    /// Reads and verifies the ledger at `path` (module docs). Any rule violation is
    /// [`HoldoutError::LedgerInvalid`] naming the first bad line.
    pub fn load(path: &Path) -> Result<Self, HoldoutError> {
        let data = std::fs::read(path).map_err(|source| HoldoutError::Io {
            path: path.to_path_buf(),
            source,
        })?;
        let (rows, summary) =
            verify_ledger_bytes(&data).map_err(|reason| HoldoutError::LedgerInvalid {
                path: path.to_path_buf(),
                reason,
            })?;
        Ok(Self { rows, summary })
    }

    pub fn summary(&self) -> &HoldoutSummary {
        &self.summary
    }

    /// Read guard of `symbol` over the half-open window [t0_us, t1_us) (µs since the UTC epoch):
    /// refused when it intersects the window of a FINAL_LOCK row naming `symbol`, whatever that
    /// row's venue, because no open event exists; BURNED windows and other symbols are readable.
    /// An empty or reversed window is [`HoldoutError::ReadWindowInvalid`].
    pub fn validate_read(
        &self,
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
    ) -> Result<(), HoldoutError> {
        if t0_us >= t1_us {
            return Err(HoldoutError::ReadWindowInvalid {
                symbol,
                t0_us,
                t1_us,
            });
        }
        for row in &self.rows {
            let RowKind::FinalLock { unit } = &row.kind else {
                continue;
            };
            if row.symbols.contains(&symbol)
                && is_overlapping(t0_us, Some(t1_us), row.t0_us, row.end_us())
            {
                return Err(HoldoutError::FinalLocked {
                    symbol,
                    t0_us,
                    t1_us,
                    lock_id: row.id.clone(),
                    unit: unit.clone(),
                    line: row.line,
                    lock_t0_us: row.t0_us,
                    lock_t1_us: row.t1_us,
                });
            }
        }
        Ok(())
    }
}

/// Python `verify_ledger_bytes`: the rows and the summary, or the reason naming the first bad line.
fn verify_ledger_bytes(data: &[u8]) -> Result<(Vec<LedgerRow>, HoldoutSummary), String> {
    if data.is_empty() {
        return Err("ledger is empty (not seeded)".to_string());
    }
    if data.contains(&b'\r') {
        return Err("ledger contains CR bytes (a CRLF checkout? the file must stay LF: gitattributes -text)".to_string());
    }
    let Some(body) = data.strip_suffix(b"\n") else {
        let torn_line = data.iter().filter(|&&byte| byte == b'\n').count() + 1;
        return Err(format!(
            "line {torn_line}: no trailing newline (torn write)"
        ));
    };
    let mut prev_sha256 = "0".repeat(64);
    let mut rows: Vec<LedgerRow> = Vec::new();
    for (index, line) in body.split(|&byte| byte == b'\n').enumerate() {
        let number = index + 1;
        let row = parse_line(line)
            .and_then(|value| check_row(number, &value, &prev_sha256))
            .map_err(|reason| format!("line {number}: {reason}"))?;
        if let Some(first) = rows.iter().find(|earlier| earlier.id == row.id) {
            return Err(format!(
                "line {number}: id {} repeats line {}",
                row.id, first.line
            ));
        }
        if rows
            .last()
            .is_some_and(|last| row.created_at_us < last.created_at_us)
        {
            return Err(format!("line {number}: created_at_us goes back in time"));
        }
        rows.push(row);
        prev_sha256 = encode_hex(&Sha256::digest(line));
    }
    validate_final_burned_separation(&rows)?;
    let final_locked = rows
        .iter()
        .filter(|row| matches!(row.kind, RowKind::FinalLock { .. }))
        .count();
    let summary = HoldoutSummary {
        rows: rows.len(),
        final_locked,
        burned: rows.len() - final_locked,
        last_sha256: prev_sha256,
    };
    Ok((rows, summary))
}

/// Python `_parse_line`: a JSON line whose canonical re-encoding is the line itself.
fn parse_line(line: &[u8]) -> Result<Value, String> {
    let value: Value =
        serde_json::from_slice(line).map_err(|error| format!("not a JSON line ({error})"))?;
    let canonical = encode_canonical(&value).map_err(|error| error.to_string())?;
    if canonical != line {
        return Err("not canonical JSON (ARCHITECTURE.md §5-6)".to_string());
    }
    Ok(value)
}

/// Python `_check_row`: one parsed line against the row schema and the chain.
fn check_row(number: usize, value: &Value, expected_prev: &str) -> Result<LedgerRow, String> {
    let Value::Object(row) = value else {
        return Err("row is not a JSON object".to_string());
    };
    let difference = compute_key_difference(row, &ROW_KEYS);
    if !difference.is_empty() {
        return Err(format!("keys {difference:?} differ from the row schema"));
    }
    let schema = field(row, "schema")?;
    if schema.as_str() != Some(LEDGER_SCHEMA) {
        return Err(format!("schema {schema} is not {LEDGER_SCHEMA}"));
    }
    let seq = field(row, "seq")?;
    if seq.as_i64().and_then(|seq| usize::try_from(seq).ok()) != Some(number) {
        return Err(format!("seq {seq} is not the line number {number}"));
    }
    let kind = field(row, "kind")?;
    let is_final_lock = match kind.as_str() {
        Some(KIND_FINAL_LOCK) => true,
        Some(KIND_BURNED) => false,
        _ => return Err(format!("kind {kind} is not BURNED or FINAL_LOCK")),
    };
    let id = field(row, "id")?;
    let id = id
        .as_str()
        .filter(|id| is_ledger_id(id))
        .ok_or_else(|| format!("id {id} is not [A-Z0-9][A-Z0-9-]*"))?;
    let symbols = parse_symbols(field(row, "symbols")?)?;
    let (t0_us, t1_us, end_open) = parse_window(field(row, "window")?)?;
    validate_identity(field(row, "identity")?)?;
    validate_venue_and_text(row)?;
    let kind = parse_kind(is_final_lock, field(row, "unit")?, end_open)?;
    let prev_sha256 = field(row, "prev_sha256")?;
    if prev_sha256.as_str() != Some(expected_prev) {
        return Err(format!(
            "prev_sha256 {prev_sha256} does not match the previous line {expected_prev}"
        ));
    }
    let created_at_us = field(row, "created_at_us")?;
    let created_at_us = created_at_us
        .as_i64()
        .filter(|at| (TIME_MIN_US..TIME_MAX_US).contains(at))
        .ok_or_else(|| format!("created_at_us {created_at_us} is outside [2009, 2100) µs"))?;
    Ok(LedgerRow {
        line: number,
        id: id.to_string(),
        kind,
        symbols,
        t0_us,
        t1_us,
        end_open,
        created_at_us,
    })
}

fn field<'a>(object: &'a Map<String, Value>, key: &str) -> Result<&'a Value, String> {
    object.get(key).ok_or_else(|| format!("missing key {key}"))
}

/// Keys present in only one of `object` and `keys` (Python `set(row) ^ ROW_KEYS`), sorted.
fn compute_key_difference(object: &Map<String, Value>, keys: &[&str]) -> Vec<String> {
    let mut difference: Vec<String> = object
        .keys()
        .filter(|key| !keys.contains(&key.as_str()))
        .cloned()
        .collect();
    difference.extend(
        keys.iter()
            .filter(|key| !object.contains_key(**key))
            .map(|key| key.to_string()),
    );
    difference.sort();
    difference
}

/// Python `_check_symbols`: distinct core codes in rank order.
fn parse_symbols(value: &Value) -> Result<Vec<Symbol>, String> {
    let codes: Option<Vec<&str>> = value
        .as_array()
        .filter(|items| !items.is_empty())
        .and_then(|items| items.iter().map(Value::as_str).collect());
    let codes =
        codes.ok_or_else(|| "symbols must be a non-empty list of core codes".to_string())?;
    let mut symbols = Vec::with_capacity(codes.len());
    let mut unknown = Vec::new();
    for code in codes {
        match Symbol::parse(code) {
            Ok(symbol) => symbols.push(symbol),
            Err(_) => unknown.push(code),
        }
    }
    if !unknown.is_empty() {
        return Err(format!(
            "symbols {unknown:?} are not core codes BTC ETH SOL XRP BNB"
        ));
    }
    if !symbols.is_sorted_by(|a, b| a < b) {
        return Err("symbols must be distinct and in rank order BTC ETH SOL XRP BNB".to_string());
    }
    Ok(symbols)
}

/// Python `_check_window`: `{end_open, t0_us, t1_us}` inside [2009-01-01, 2100-01-01] →
/// `(t0_us, t1_us, end_open)`.
fn parse_window(value: &Value) -> Result<(i64, i64, bool), String> {
    let shape = || format!("window must be an object with keys {WINDOW_KEYS:?}");
    let Value::Object(window) = value else {
        return Err(shape());
    };
    if !compute_key_difference(window, &WINDOW_KEYS).is_empty() {
        return Err(shape());
    }
    let (Some(t0_us), Some(t1_us), Some(end_open)) = (
        field(window, "t0_us")?.as_i64(),
        field(window, "t1_us")?.as_i64(),
        field(window, "end_open")?.as_bool(),
    ) else {
        return Err("window.t0_us/t1_us must be integers and window.end_open a bool".to_string());
    };
    if !((TIME_MIN_US..t1_us).contains(&t0_us) && t1_us <= TIME_MAX_US) {
        return Err(format!(
            "window [{t0_us}, {t1_us}) is not a µs interval inside [2009-01-01, 2100-01-01)"
        ));
    }
    Ok((t0_us, t1_us, end_open))
}

/// Python `_check_identity`: null, or a non-empty object of non-blank strings or string lists.
fn validate_identity(value: &Value) -> Result<(), String> {
    let identity = match value {
        Value::Null => return Ok(()),
        Value::Object(identity) if !identity.is_empty() => identity,
        _ => return Err("identity must be null or a non-empty object".to_string()),
    };
    for (key, item) in identity {
        let is_key = !key.is_empty()
            && key
                .bytes()
                .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_');
        if !is_key {
            return Err(format!("identity key {key:?} is not [a-z0-9_]+"));
        }
        match item {
            Value::Array(items) if items.is_empty() || !items.iter().all(is_text) => {
                return Err(format!(
                    "identity.{key} must be a non-empty list of non-empty strings"
                ));
            }
            Value::Array(_) => {}
            other if !is_text(other) => {
                return Err(format!("identity.{key} must be a non-empty string or list"));
            }
            _ => {}
        }
    }
    Ok(())
}

fn validate_venue_and_text(row: &Map<String, Value>) -> Result<(), String> {
    let venue = field(row, "venue")?;
    if !venue.as_str().is_some_and(|venue| VENUES.contains(&venue)) {
        return Err(format!("venue {venue} is not one of {VENUES:?}"));
    }
    if !is_text(field(row, "reason")?) || !is_text(field(row, "source")?) {
        return Err("reason and source must be non-empty strings".to_string());
    }
    Ok(())
}

/// A FINAL_LOCK row carries its opening unit and a closed window; a BURNED row has no unit.
fn parse_kind(is_final_lock: bool, unit: &Value, end_open: bool) -> Result<RowKind, String> {
    if is_final_lock {
        return match unit.as_str() {
            Some(unit) if is_ledger_id(unit) && !end_open => Ok(RowKind::FinalLock {
                unit: unit.to_string(),
            }),
            _ => Err(
                "a FINAL_LOCK row needs a unit [A-Z0-9][A-Z0-9-]* and a closed window".to_string(),
            ),
        };
    }
    if unit.is_null() {
        Ok(RowKind::Burned)
    } else {
        Err("a BURNED row has no unit".to_string())
    }
}

/// `[A-Z0-9][A-Z0-9-]*` (Python `_ID.fullmatch`).
fn is_ledger_id(text: &str) -> bool {
    let mut bytes = text.bytes();
    bytes
        .next()
        .is_some_and(|first| first.is_ascii_uppercase() || first.is_ascii_digit())
        && bytes.all(|byte| byte.is_ascii_uppercase() || byte.is_ascii_digit() || byte == b'-')
}

/// Python `_is_text`: a string that `str.strip()` does not empty.
fn is_text(value: &Value) -> bool {
    value
        .as_str()
        .is_some_and(|text| !text.chars().all(is_python_space))
}

/// Python `str.isspace()`: Unicode White_Space (`char::is_whitespace`) plus U+001C..U+001F, which
/// Python counts as whitespace (bidi class B/S) and Rust does not.
fn is_python_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// T134: no FINAL_LOCK window overlaps a BURNED window of a shared symbol (venues ignored).
fn validate_final_burned_separation(rows: &[LedgerRow]) -> Result<(), String> {
    let burned: Vec<&LedgerRow> = rows
        .iter()
        .filter(|row| row.kind == RowKind::Burned)
        .collect();
    let locks = rows
        .iter()
        .filter(|row| matches!(row.kind, RowKind::FinalLock { .. }));
    for lock in locks {
        for row in &burned {
            let shared: Vec<&str> = lock
                .symbols
                .iter()
                .filter(|symbol| row.symbols.contains(symbol))
                .map(|symbol| symbol.code())
                .collect();
            if !shared.is_empty()
                && is_overlapping(lock.t0_us, lock.end_us(), row.t0_us, row.end_us())
            {
                return Err(format!(
                    "line {}: FINAL_LOCK {} overlaps BURNED {} (line {}) for {shared:?} (T134)",
                    lock.line, lock.id, row.id, row.line
                ));
            }
        }
    }
    Ok(())
}

/// Half-open windows [a_t0, a_end) and [b_t0, b_end) intersect; `None` = open end (+∞).
fn is_overlapping(a_t0: i64, a_end: Option<i64>, b_t0: i64, b_end: Option<i64>) -> bool {
    b_end.is_none_or(|end| a_t0 < end) && a_end.is_none_or(|end| b_t0 < end)
}
