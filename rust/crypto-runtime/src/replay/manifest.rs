//! Run manifest of `crypto-runtime replay --stage scenario` (PLAN I26 C50-14 "사전 등록"): the
//! symbols, windows, sTFs, history-start rule, policy set and its `config_hash`, trend window and
//! outcome horizon, fixed before the run and checked by it. JSON, `deny_unknown_fields`.
//!
//! Window rule (C50-14 "창 = BURNED ∪ RESEARCH만", T27′ · T134): every `(symbol, window)` is
//! refused when it meets a FINAL_LOCK row of that symbol (the holdout read guard,
//! `HoldoutLedger::validate_read`), and must lie inside the union of the symbol's BURNED rows —
//! the ledger has no RESEARCH or VALIDATION kind yet (its loader refuses any other kind), so a
//! window outside BURNED is unclassified and refused.
//!
//! History start rule `WARMUP_AFTER_LOCK` (decided here): the MO1 open `map.*` warm-up months
//! before the month of the first close (`map dump`'s `S_T`), moved forward to the end of any
//! FINAL_LOCK window of the symbol that ends by the first close, so no read of the run meets a
//! locked window; it stays fixed for the whole window (the LSM keys, `dump::lsm` module docs).
//!
//! `config_hash` = the domain canonical digest (tag `crypto.v3.scenario_replay.config.v2`) of the
//! policy set's parsed values, one section per policy (map, LSM, trend, scenario at their §12
//! initial values, each its serde field map: integers, e8 `Rate`s, enum names — no floats, no
//! `Debug` text; ARCHITECTURE §5-6 "config_hash = 파싱 값의 섹션별 정준 해시"), the tick, the trend
//! window, the horizon and history rules.
//!
//! Field rule: a new policy parameter changes the hash even at its default (the manifest is
//! re-registered). An ablation-only switch that is OFF by default is left out of the hash at its
//! default (`skip_serializing_if` on the field: `MapPolicy.level_scope` · `zone_geometry`,
//! `LsmPolicy.eps_uncertainty_c`, `ScenarioPolicy.room_gate` · `range_rejection_rank`), so adding
//! one never invalidates a pre-registered manifest; any non-default value is serialized and
//! changes the hash. A new default-off switch must declare the same attribute. The run refuses a manifest whose `config_hash` differs from
//! the computed one (the refusal names the computed value). v1 (tag `…config.v1`, `Debug` forms)
//! is history: the C50-11 · C50-14 manifests were re-registered as `*_manifest.v2.json`.
use std::collections::BTreeSet;
use std::path::Path;

use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::policy::{LsmPolicy, MapPolicy, TrendPolicy};
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_store::holdout::HoldoutLedger;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::ReplayError;
use crate::dump::map_close::{compute_history_start, compute_warm_up_months};
use crate::dump::{parse_minute_instant, parse_tick_arg, parse_venue_arg};

pub const MANIFEST_SCHEMA: &str = "crypto.v3.scenario_replay.manifest.v1";
const CONFIG_TAG: &str = "crypto.v3.scenario_replay.config.v2";
const MANIFEST_TAG: &str = "crypto.v3.scenario_replay.manifest.v1";
pub const POLICY_SET: &str = "v3_initial";
pub const HISTORY_RULE: &str = "WARMUP_AFTER_LOCK";
pub const HORIZON_RULE: &str = "CARD_TTL";

/// One `[from, to)` window (RFC 3339 UTC, 1-minute grid).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WindowSpec {
    pub from: String,
    pub to: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SymbolSpec {
    pub symbol: String,
    pub windows: Vec<WindowSpec>,
}

/// The manifest file (module docs).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReplayManifest {
    pub schema: String,
    pub run_id: String,
    /// `scenario`.
    pub stage: String,
    pub venue: String,
    pub symbols: Vec<SymbolSpec>,
    /// Subset of `H1`, `H4`.
    pub stfs: Vec<String>,
    pub history_start_rule: String,
    pub policy_set: String,
    /// Instrument tick as a decimal price; `null` = the e8 grid unit (as the dumps).
    pub tick: Option<String>,
    /// Confirmed bars per TF a trend reading reads (`dump::lsm::TrendRequest::trend_bars`).
    pub trend_bars: u32,
    /// `CARD_TTL`: an outcome is followed for the card's `ttl_bars` sTF bars after TRIGGERED.
    pub horizon: String,
    pub config_hash: String,
    /// When the manifest was registered (recorded, not checked).
    pub registered_at: String,
}

/// One validated window of one symbol.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RunWindow {
    pub symbol: Symbol,
    pub from_us: i64,
    pub to_us: i64,
    /// Fixed history start (module docs).
    pub history_start: Ts,
}

/// A validated manifest.
#[derive(Debug, Clone)]
pub struct ValidManifest {
    pub manifest: ReplayManifest,
    pub venue: Venue,
    /// Ascending (H1 before H4).
    pub stfs: Vec<Tf>,
    pub tick: Px,
    pub windows: Vec<RunWindow>,
    pub config_hash: Digest32,
    pub manifest_hash: Digest32,
}

/// The policy sections of `config_hash` (module docs).
#[derive(Serialize)]
struct PolicySections {
    map: MapPolicy,
    lsm: LsmPolicy,
    trend: TrendPolicy,
    scenario: ScenarioPolicy,
}

#[derive(Serialize)]
struct ConfigDescription {
    policy_set: &'static str,
    policies: PolicySections,
    tick_e8: i64,
    trend_bars: u32,
    horizon: &'static str,
    history_start_rule: &'static str,
}

/// `config_hash` of the policy set with `tick` and `trend_bars` (module docs).
pub fn compute_config_hash(tick: Px, trend_bars: u32) -> Result<Digest32, ReplayError> {
    let description = ConfigDescription {
        policy_set: POLICY_SET,
        policies: PolicySections {
            map: MapPolicy::v3_initial(),
            lsm: LsmPolicy::v3_initial(),
            trend: TrendPolicy::v3_initial(),
            scenario: ScenarioPolicy::v3_initial(),
        },
        tick_e8: tick.0,
        trend_bars,
        horizon: HORIZON_RULE,
        history_start_rule: HISTORY_RULE,
    };
    Ok(canonical_digest(CONFIG_TAG, &description)?)
}

fn refuse(rule: &'static str, detail: impl Into<String>) -> ReplayError {
    ReplayError::Manifest {
        rule,
        detail: detail.into(),
    }
}

/// Reads and checks the manifest at `path` against `ledger` (module docs).
pub fn load_manifest(
    path: &Path,
    ledger_path: &Path,
    ledger: &HoldoutLedger,
) -> Result<ValidManifest, ReplayError> {
    let bytes = std::fs::read(path).map_err(|source| ReplayError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let value: Value = serde_json::from_slice(&bytes)?;
    let manifest: ReplayManifest = serde_json::from_value(value.clone())?;
    let manifest_hash = canonical_digest(MANIFEST_TAG, &value)?;
    let fixed = [
        (manifest.schema.as_str(), MANIFEST_SCHEMA, "schema"),
        (manifest.stage.as_str(), "scenario", "stage"),
        (manifest.policy_set.as_str(), POLICY_SET, "policy_set"),
        (
            manifest.history_start_rule.as_str(),
            HISTORY_RULE,
            "history_start_rule",
        ),
        (manifest.horizon.as_str(), HORIZON_RULE, "horizon"),
    ];
    for (found, expected, name) in fixed {
        if found != expected {
            return Err(refuse(
                "fixed field",
                format!("{name} = {found:?}, expected {expected:?}"),
            ));
        }
    }
    let venue = parse_venue_arg(&manifest.venue)?;
    let tick = match &manifest.tick {
        Some(text) => parse_tick_arg(text)?,
        None => Px(1),
    };
    let stfs = parse_stfs(&manifest.stfs)?;
    if manifest.trend_bars == 0 {
        return Err(refuse("trend_bars", "at least one bar"));
    }
    let config_hash = compute_config_hash(tick, manifest.trend_bars)?;
    if manifest.config_hash != config_hash.to_hex() {
        return Err(refuse(
            "config_hash",
            format!(
                "manifest {} differs from the computed {}",
                manifest.config_hash,
                config_hash.to_hex()
            ),
        ));
    }
    let rows = read_ledger_windows(ledger_path)?;
    let mut windows = Vec::new();
    let mut seen = BTreeSet::new();
    for spec in &manifest.symbols {
        let symbol =
            Symbol::parse(&spec.symbol).map_err(|_| refuse("symbol", spec.symbol.clone()))?;
        if !seen.insert(symbol) {
            return Err(refuse("symbol", format!("{symbol} listed twice")));
        }
        for window in &spec.windows {
            windows.push(validate_window(symbol, window, &stfs, ledger, &rows)?);
        }
    }
    windows.sort_by_key(|window| (window.symbol, window.from_us));
    Ok(ValidManifest {
        manifest,
        venue,
        stfs,
        tick,
        windows,
        config_hash,
        manifest_hash,
    })
}

fn parse_stfs(names: &[String]) -> Result<Vec<Tf>, ReplayError> {
    let mut stfs = BTreeSet::new();
    for name in names {
        let tf = match name.as_str() {
            "H1" => Tf::H1,
            "H4" => Tf::H4,
            _ => return Err(refuse("stfs", format!("{name:?} is not H1 or H4"))),
        };
        stfs.insert(tf);
    }
    if stfs.is_empty() {
        return Err(refuse("stfs", "at least one sTF"));
    }
    Ok(stfs.into_iter().collect())
}

/// One ledger row as the window rule reads it.
#[derive(Debug, Clone)]
struct LedgerWindow {
    burned: bool,
    symbols: Vec<Symbol>,
    t0_us: i64,
    /// `None` = open end.
    t1_us: Option<i64>,
}

/// The ledger rows' kind, symbols and window. The file was verified by `HoldoutLedger::load`
/// first; `crypto_store::holdout` exposes no row list, so the rows are read here (read only).
fn read_ledger_windows(path: &Path) -> Result<Vec<LedgerWindow>, ReplayError> {
    let text = std::fs::read_to_string(path).map_err(|source| ReplayError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let mut rows = Vec::new();
    for line in text.lines() {
        let row: Value = serde_json::from_str(line)?;
        let symbols = row["symbols"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|code| code.as_str().and_then(|code| Symbol::parse(code).ok()))
            .collect();
        let window = &row["window"];
        let end_open = window["end_open"].as_bool().unwrap_or(false);
        rows.push(LedgerWindow {
            burned: row["kind"] == "BURNED",
            symbols,
            t0_us: window["t0_us"].as_i64().unwrap_or(i64::MAX),
            t1_us: if end_open {
                None
            } else {
                window["t1_us"].as_i64()
            },
        });
    }
    Ok(rows)
}

fn validate_window(
    symbol: Symbol,
    spec: &WindowSpec,
    stfs: &[Tf],
    ledger: &HoldoutLedger,
    rows: &[LedgerWindow],
) -> Result<RunWindow, ReplayError> {
    let from_us = parse_minute_instant("from", &spec.from)?;
    let to_us = parse_minute_instant("to", &spec.to)?;
    if from_us >= to_us {
        return Err(refuse(
            "window",
            format!("{symbol} {} ≥ {}", spec.from, spec.to),
        ));
    }
    ledger.validate_read(symbol, from_us, to_us)?;
    if !is_burned(symbol, from_us, to_us, rows) {
        return Err(refuse(
            "window outside BURNED",
            format!(
                "{symbol} [{}, {}) is not inside the symbol's BURNED rows (RESEARCH/VALIDATION are not declared in the ledger)",
                spec.from, spec.to
            ),
        ));
    }
    let grid = stfs.first().copied().unwrap_or(Tf::H1);
    let first_close = grid.bar_close(grid.bar_open(Ts(from_us - 1))?)?;
    let history_start = compute_history_after_lock(symbol, first_close, rows)?;
    Ok(RunWindow {
        symbol,
        from_us,
        to_us,
        history_start,
    })
}

/// `WARMUP_AFTER_LOCK` (module docs): the warm-up start of `first_close`, moved past the end of
/// every FINAL_LOCK window of `symbol` that ends by `first_close`.
fn compute_history_after_lock(
    symbol: Symbol,
    first_close: Ts,
    rows: &[LedgerWindow],
) -> Result<Ts, ReplayError> {
    let warm_up = compute_warm_up_months(&MapPolicy::v3_initial());
    let mut history_start = compute_history_start(first_close, warm_up)?;
    for row in rows
        .iter()
        .filter(|row| !row.burned && row.symbols.contains(&symbol))
    {
        if let Some(end) = row.t1_us.filter(|end| *end <= first_close.0) {
            history_start = history_start.max(Ts(end));
        }
    }
    Ok(history_start)
}

/// [`HISTORY_RULE`] over the ledger file at `ledger_path` (`perf step` uses the replay's rule).
pub fn read_history_start(
    ledger_path: &Path,
    symbol: Symbol,
    first_close: Ts,
) -> Result<Ts, ReplayError> {
    compute_history_after_lock(symbol, first_close, &read_ledger_windows(ledger_path)?)
}

/// `[t0, t1)` lies inside the union of the BURNED rows naming `symbol`.
fn is_burned(symbol: Symbol, t0: i64, t1: i64, rows: &[LedgerWindow]) -> bool {
    let mut spans: Vec<(i64, Option<i64>)> = rows
        .iter()
        .filter(|row| row.burned && row.symbols.contains(&symbol))
        .map(|row| (row.t0_us, row.t1_us))
        .collect();
    spans.sort();
    let mut covered = t0;
    for (start, end) in spans {
        if start > covered {
            break;
        }
        match end {
            None => return true,
            Some(end) => covered = covered.max(end),
        }
        if covered >= t1 {
            return true;
        }
    }
    covered >= t1
}
