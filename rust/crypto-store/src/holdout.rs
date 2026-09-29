//! Holdout ledger loader and read guard (ARCHITECTURE.md §3-2 row d · §10-5, PLAN I22 C20-11,
//! STRATEGY.md T27′ · T123 · T134).
//!
//! **Loader** ([`HoldoutLedger::load`]) accepts `config/v3/holdout_ledger.jsonl` ([`LEDGER_PATH`])
//! exactly when `python/src/crypto_etl/holdout.py::verify_ledger_bytes` does, checking in the same
//! order and naming the same line and field:
//! 1. not empty, no CR byte, ends with `\n`; every line is canonical JSON (`crypto_domain::canonical`
//!    = `crypto_contracts.canon`) of an object with exactly the 13 row keys;
//! 2. `schema` = [`LEDGER_SCHEMA`], `seq` = the 1-based line number, `kind` ∈ {`BURNED`,
//!    `FINAL_LOCK`, `RESEARCH`, `VALIDATION`} — any other kind refuses the ledger (fail closed: an
//!    event of a newer writer is never read as absent), `id` and the `unit` of a FINAL_LOCK or
//!    VALIDATION row match `[A-Z0-9][A-Z0-9-]*` (closed window), a BURNED or RESEARCH `unit` is
//!    null, a RESEARCH window is closed;
//! 3. `symbols` = distinct core codes in rank order; `window` = `{end_open, t0_us, t1_us}` with
//!    2009-01-01 ≤ t0_us < t1_us ≤ 2100-01-01 (µs, UTC), `end_open` (read as [t0_us, +∞)) only on
//!    BURNED rows; `identity` null or a non-empty object (`[a-z0-9_]+` keys, non-blank string or
//!    non-empty string-list values); `venue` ∈ {`*`, `binance_um`, `kraken`}; `reason` and
//!    `source` non-blank (Python `str.strip()`: Unicode White_Space plus U+001C..U+001F);
//! 4. `prev_sha256` = lowercase hex SHA-256 of the previous line without its `\n` (64 zeros on
//!    line 1); `created_at_us` in [2009-01-01, 2100-01-01) and never decreasing; ids unique;
//! 5. no FINAL_LOCK window overlaps any other row's window of a shared symbol, whatever the venues
//!    (T134), and no VALIDATION window overlaps a RESEARCH window of a shared symbol (EVID-00).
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
//! refused. BURNED, RESEARCH and VALIDATION windows are readable.
//!
//! **Evaluation guard** ([`HoldoutLedger::validate_evaluation`], EVID-00 "RESEARCH → VALIDATION 1회
//! → FINAL 1회"): the window an outcome-producing run evaluates (replay / ablation / ladder) is
//! refused when it meets a FINAL_LOCK row or a VALIDATION row of the symbol — VALIDATION is an
//! evaluation lock, not a read lock: its bars are BURNED already, so reading them as history (map
//! warm-up, dumps) stays allowed; what stays closed until its opening event is judging outcomes
//! inside it (decision 2026-09-29, `pipeline/results/session_20260929_v3_i33/c90_02.md`). No open
//! event kind exists yet, so every intersection is refused.
//!
//! **Writer** ([`append_declaration`], the single writer after the seed, ARCHITECTURE.md §3-2 row
//! d): appends one RESEARCH or VALIDATION row — the new bytes are verified as a whole ledger before
//! anything is written, the append holds `<ledger>.lock` (create-new; a leftover lock refuses the
//! write) and is synced.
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
const KIND_RESEARCH: &str = "RESEARCH";
const KIND_VALIDATION: &str = "VALIDATION";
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
    #[error(
        "holdout evaluation {symbol} [{t0_us}, {t1_us}) intersects VALIDATION {lock_id} (unit {unit}, ledger line {line}, window [{lock_t0_us}, {lock_t1_us})), which has no open event (EVID-00: judged once, after the RESEARCH selection)"
    )]
    ValidationLocked {
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
        lock_id: String,
        unit: String,
        line: usize,
        lock_t0_us: i64,
        lock_t1_us: i64,
    },
    /// The declaration writer refused (a new row that breaks a loader rule, a leftover lock).
    #[error("holdout ledger {path}: declaration refused: {reason}")]
    DeclarationRefused { path: PathBuf, reason: String },
}

/// Counts of a loaded ledger (`LedgerSummary` of the Python module).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HoldoutSummary {
    pub rows: usize,
    pub final_locked: usize,
    pub burned: usize,
    pub research: usize,
    pub validation: usize,
    /// Lowercase hex SHA-256 of the last line without its `\n` (the seed prints it as
    /// `last_sha256`).
    pub last_sha256: String,
}

impl HoldoutSummary {
    /// `chain=ok final_locked=<n> burned=<n>` (+ ` research=<n> validation=<n>` once either kind
    /// exists), the line `crypto_etl holdout verify` prints.
    pub fn status_line(&self) -> String {
        let mut line = format!(
            "chain=ok final_locked={} burned={}",
            self.final_locked, self.burned
        );
        if self.research > 0 || self.validation > 0 {
            line.push_str(&format!(
                " research={} validation={}",
                self.research, self.validation
            ));
        }
        line
    }
}

/// Kind of a declared row ([`append_declaration`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeclaredKind {
    Research,
    Validation,
}

/// One RESEARCH or VALIDATION row to append (module docs). `unit` is required for VALIDATION and
/// must be `None` for RESEARCH; the window is closed, venue `*`, identity null.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Declaration {
    pub kind: DeclaredKind,
    pub id: String,
    pub unit: Option<String>,
    pub symbols: Vec<Symbol>,
    pub t0_us: i64,
    pub t1_us: i64,
    pub reason: String,
    pub source: String,
    /// `created_at_us` candidate (the writer's clock); raised to the last row's value if earlier.
    pub now_us: i64,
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
    Research,
    /// `unit` = the opening unit of the one VALIDATION comparison.
    Validation {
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

    /// Evaluation guard (module docs): [`Self::validate_read`], then refused when [t0_us, t1_us)
    /// intersects a VALIDATION row naming `symbol` (no open event exists yet).
    pub fn validate_evaluation(
        &self,
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
    ) -> Result<(), HoldoutError> {
        self.validate_read(symbol, t0_us, t1_us)?;
        for row in &self.rows {
            let RowKind::Validation { unit } = &row.kind else {
                continue;
            };
            if row.symbols.contains(&symbol)
                && is_overlapping(t0_us, Some(t1_us), row.t0_us, row.end_us())
            {
                return Err(HoldoutError::ValidationLocked {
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

    /// `[t0_us, t1_us)` of `symbol` lies inside the union of its BURNED and RESEARCH windows (the
    /// windows a research run may evaluate, C50-14 "창 = BURNED ∪ RESEARCH만").
    pub fn is_research_readable(&self, symbol: Symbol, t0_us: i64, t1_us: i64) -> bool {
        let mut spans: Vec<(i64, Option<i64>)> = self
            .rows
            .iter()
            .filter(|row| matches!(row.kind, RowKind::Burned | RowKind::Research))
            .filter(|row| row.symbols.contains(&symbol))
            .map(|row| (row.t0_us, row.end_us()))
            .collect();
        spans.sort();
        let mut covered = t0_us;
        for (start, end) in spans {
            if start > covered {
                return false;
            }
            match end {
                None => return true,
                Some(end) => covered = covered.max(end),
            }
            if covered >= t1_us {
                return true;
            }
        }
        covered >= t1_us
    }

    /// The RESEARCH windows `[t0_us, t1_us)` of `symbol`, in ledger order (the ladder's run windows).
    pub fn research_windows(&self, symbol: Symbol) -> Vec<(String, i64, i64)> {
        self.rows
            .iter()
            .filter(|row| row.kind == RowKind::Research && row.symbols.contains(&symbol))
            .map(|row| (row.id.clone(), row.t0_us, row.t1_us))
            .collect()
    }
}

/// Appends `declaration` to the ledger at `path` (module docs "Writer") and returns the new summary.
pub fn append_declaration(
    path: &Path,
    declaration: &Declaration,
) -> Result<HoldoutSummary, HoldoutError> {
    let refused = |reason: String| HoldoutError::DeclarationRefused {
        path: path.to_path_buf(),
        reason,
    };
    let data = std::fs::read(path).map_err(|source| HoldoutError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let (rows, summary) =
        verify_ledger_bytes(&data).map_err(|reason| HoldoutError::LedgerInvalid {
            path: path.to_path_buf(),
            reason,
        })?;
    let created_at_us = rows.last().map_or(declaration.now_us, |last| {
        last.created_at_us.max(declaration.now_us)
    });
    let line = encode_declaration(
        declaration,
        rows.len() + 1,
        &summary.last_sha256,
        created_at_us,
    )
    .map_err(&refused)?;
    let mut next = data.clone();
    next.extend_from_slice(&line);
    next.push(b'\n');
    let (_, next_summary) = verify_ledger_bytes(&next).map_err(&refused)?;
    write_appended_line(path, &line).map_err(|source| HoldoutError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    Ok(next_summary)
}

fn encode_declaration(
    declaration: &Declaration,
    seq: usize,
    prev_sha256: &str,
    created_at_us: i64,
) -> Result<Vec<u8>, String> {
    let kind = match declaration.kind {
        DeclaredKind::Research => KIND_RESEARCH,
        DeclaredKind::Validation => KIND_VALIDATION,
    };
    let symbols: Vec<&str> = declaration
        .symbols
        .iter()
        .map(|symbol| symbol.code())
        .collect();
    let row = serde_json::json!({
        "created_at_us": created_at_us,
        "id": declaration.id,
        "identity": Value::Null,
        "kind": kind,
        "prev_sha256": prev_sha256,
        "reason": declaration.reason,
        "schema": LEDGER_SCHEMA,
        "seq": seq,
        "source": declaration.source,
        "symbols": symbols,
        "unit": declaration.unit,
        "venue": "*",
        "window": {"end_open": false, "t0_us": declaration.t0_us, "t1_us": declaration.t1_us},
    });
    encode_canonical(&row).map_err(|error| error.to_string())
}

/// Appends `line` + `\n` under `<path>.lock` (create-new) and syncs the file.
fn write_appended_line(path: &Path, line: &[u8]) -> io::Result<()> {
    use std::io::Write as _;
    let mut lock_name = path.as_os_str().to_owned();
    lock_name.push(".lock");
    let lock_path = PathBuf::from(lock_name);
    std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&lock_path)?;
    let written = (|| {
        let mut file = std::fs::OpenOptions::new().append(true).open(path)?;
        file.write_all(line)?;
        file.write_all(b"\n")?;
        file.sync_all()
    })();
    let unlocked = std::fs::remove_file(&lock_path);
    written.and(unlocked)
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
    validate_separation(
        &rows,
        |row| matches!(row.kind, RowKind::FinalLock { .. }),
        |row| !matches!(row.kind, RowKind::FinalLock { .. }),
        "(T134)",
    )?;
    validate_separation(
        &rows,
        |row| matches!(row.kind, RowKind::Validation { .. }),
        |row| row.kind == RowKind::Research,
        "(EVID-00)",
    )?;
    let count = |wanted: fn(&RowKind) -> bool| rows.iter().filter(|row| wanted(&row.kind)).count();
    let summary = HoldoutSummary {
        rows: rows.len(),
        final_locked: count(|kind| matches!(kind, RowKind::FinalLock { .. })),
        burned: count(|kind| *kind == RowKind::Burned),
        research: count(|kind| *kind == RowKind::Research),
        validation: count(|kind| matches!(kind, RowKind::Validation { .. })),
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
    let kind_value = field(row, "kind")?;
    let kind_name = match kind_value.as_str() {
        Some(name @ (KIND_BURNED | KIND_FINAL_LOCK | KIND_RESEARCH | KIND_VALIDATION)) => name,
        _ => {
            return Err(format!(
                "kind {kind_value} is not BURNED, FINAL_LOCK, RESEARCH or VALIDATION"
            ));
        }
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
    let kind = parse_kind(kind_name, field(row, "unit")?, end_open)?;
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

/// A FINAL_LOCK or VALIDATION row carries its opening unit and a closed window; a BURNED or
/// RESEARCH row has no unit; a RESEARCH window is closed.
fn parse_kind(kind: &str, unit: &Value, end_open: bool) -> Result<RowKind, String> {
    if kind == KIND_FINAL_LOCK || kind == KIND_VALIDATION {
        let Some(unit) = unit.as_str().filter(|unit| is_ledger_id(unit) && !end_open) else {
            return Err(format!(
                "a {kind} row needs a unit [A-Z0-9][A-Z0-9-]* and a closed window"
            ));
        };
        let unit = unit.to_string();
        return Ok(if kind == KIND_FINAL_LOCK {
            RowKind::FinalLock { unit }
        } else {
            RowKind::Validation { unit }
        });
    }
    if !unit.is_null() {
        return Err(format!("a {kind} row has no unit"));
    }
    if kind == KIND_RESEARCH {
        return if end_open {
            Err("a RESEARCH row needs a closed window".to_string())
        } else {
            Ok(RowKind::Research)
        };
    }
    Ok(RowKind::Burned)
}

fn kind_name(kind: &RowKind) -> &'static str {
    match kind {
        RowKind::Burned => KIND_BURNED,
        RowKind::FinalLock { .. } => KIND_FINAL_LOCK,
        RowKind::Research => KIND_RESEARCH,
        RowKind::Validation { .. } => KIND_VALIDATION,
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

/// No `is_lock` row's window overlaps an `is_other` row's window of a shared symbol (venues
/// ignored): T134 (FINAL_LOCK vs every other kind) and EVID-00 (VALIDATION vs RESEARCH).
fn validate_separation(
    rows: &[LedgerRow],
    is_lock: impl Fn(&LedgerRow) -> bool,
    is_other: impl Fn(&LedgerRow) -> bool,
    rule: &str,
) -> Result<(), String> {
    let others: Vec<&LedgerRow> = rows.iter().filter(|row| is_other(row)).collect();
    for lock in rows.iter().filter(|row| is_lock(row)) {
        for row in &others {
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
                    "line {}: {} {} overlaps {} {} (line {}) for {shared:?} {rule}",
                    lock.line,
                    kind_name(&lock.kind),
                    lock.id,
                    kind_name(&row.kind),
                    row.id,
                    row.line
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
