//! Context layer ⑤ options (PLAN I38-e C90-22): the lake's Deribit artifacts under `<lake root>/options/`,
//! loaded once per run and read PIT at every step through the pure functions of
//! `crypto_scenario::options_ctx`. BTC/ETH only — Deribit lists no other core-symbol option chain; any other
//! symbol reads `None` from every accessor (structurally MISSING, never a boot failure, module doc of
//! `super::text_ctx` "Historical coverage" applies the same way here).
//!
//! - `dvol_<currency>.v1.json` (`crypto_etl options dvol`; registry — options DVOL history, ARCHITECTURE §3-3/
//!   §3-4 style): DVOL OHLC close → the implied-vol regime (card evidence `VOL_REGIME`, record only).
//! - `gamma_<currency>.v1.json` (`crypto_etl options gamma`): one forward-only, append-only GEX snapshot per
//!   fetch → the card evidence `OPTIONS_GAMMA` while that snapshot is the newest one at/before the step.
//!
//! **Load checks**: the file exists and parses with the expected schema; DVOL rows ascend by `at_us`. A DVOL row is
//! a 1h candle stamped at its open, so it is available at its close (`available_at = at_us + 1 h`, v61 review #9b:
//! stamping it at the open read the candle's close up to an hour early — an S0 lookahead even for record-only
//! `VOL_REGIME`); GEX rows ascend by `snapshot_at_us` per currency (`available_at == snapshot_at_us`, the fetch
//! instant). A missing file is empty (MISSING), not a refusal — module doc "BTC/ETH only".
use std::path::Path;

use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_scenario::options_ctx::{
    DvolObservation, DvolRegime, GammaSnapshot, VolRegimePolicy, evaluate_vol_regime,
    validate_dvol_series,
};
use serde::{Deserialize, Serialize};

use super::ContextSwitches;
use crate::replay::ReplayError;

pub const OPTIONS_DIR: &str = "options";

/// Deribit DVOL candle length (resolution 3600 s, `crypto_etl options dvol`): a row stamped at its open is
/// available at `at_us + DVOL_BAR_US` (v61 review #9b).
pub const DVOL_BAR_US: i64 = 3_600_000_000;
pub const DVOL_SCHEMA: &str = "crypto.v3.options_dvol.v1";
pub const GAMMA_SCHEMA: &str = "crypto.v3.options_gamma.v1";
/// Tag of the digest of the options rows a run reads (fingerprint).
pub const ARTIFACT_TAG: &str = "crypto.v3.OptionsArtifact.v1";

fn currency_of(symbol: Symbol) -> Option<&'static str> {
    match symbol {
        Symbol::BTC => Some("BTC"),
        Symbol::ETH => Some("ETH"),
        _ => None,
    }
}

fn dvol_file(currency: &str) -> String {
    format!("dvol_{}.v1.json", currency.to_lowercase())
}

fn gamma_file(currency: &str) -> String {
    format!("gamma_{}.v1.json", currency.to_lowercase())
}

#[derive(Debug, Deserialize)]
struct DvolRowDoc {
    at_us: i64,
    close_e8: i64,
}

#[derive(Debug, Deserialize)]
struct DvolDoc {
    schema: String,
    currency: String,
    rows: Vec<DvolRowDoc>,
}

#[derive(Debug, Deserialize)]
struct WallDoc {
    #[allow(dead_code)]
    strike_e8: i64,
    #[allow(dead_code)]
    call_open_interest_e8: i64,
    #[allow(dead_code)]
    put_open_interest_e8: i64,
    #[allow(dead_code)]
    gamma_notional_e8: i64,
}

#[derive(Debug, Deserialize)]
struct GammaRowDoc {
    snapshot_at_us: i64,
    currency: String,
    #[allow(dead_code)]
    spot_e8: i64,
    gex_total_e8: i64,
    #[allow(dead_code)]
    gamma_notional_total_e8: i64,
    #[allow(dead_code)]
    sign_convention: String,
    call_wall_e8: Option<i64>,
    put_wall_e8: Option<i64>,
    #[allow(dead_code)]
    walls: Vec<WallDoc>,
}

#[derive(Debug, Deserialize)]
struct GammaDoc {
    schema: String,
    rows: Vec<GammaRowDoc>,
}

/// One currency's loaded options inputs.
#[derive(Debug, Clone, Default, PartialEq)]
pub(super) struct LoadedCurrency {
    pub(super) dvol: Vec<DvolObservation>,
    pub(super) gamma: Vec<GammaSnapshot>,
}

/// Options inputs of one run (module doc); empty per currency when its files are absent or the switch is off.
#[derive(Debug, Clone, Default)]
pub struct OptionsContext {
    pub(super) btc: LoadedCurrency,
    pub(super) eth: LoadedCurrency,
    pub(super) digest: Option<Digest32>,
}

/// No options inputs (synthetic kernels, runs with the switch off).
pub static EMPTY_OPTIONS: OptionsContext = OptionsContext {
    btc: LoadedCurrency {
        dvol: Vec::new(),
        gamma: Vec::new(),
    },
    eth: LoadedCurrency {
        dvol: Vec::new(),
        gamma: Vec::new(),
    },
    digest: None,
};

impl OptionsContext {
    pub fn capture_snapshot_identity(
        &self,
    ) -> Result<Digest32, crypto_domain::error::ContractError> {
        use super::immutable_identity::SemanticHasher;
        let mut hash = SemanticHasher::new("crypto.v3.OptionsContextSemantic.v1");
        let policy = VolRegimePolicy::INITIAL;
        hash.value(&(
            policy.window,
            policy.min_samples,
            policy.high_pct_e8,
            policy.low_pct_e8,
            policy.max_age,
            self.digest.is_some(),
        ))?;
        for (currency, loaded) in [("BTC", &self.btc), ("ETH", &self.eth)] {
            hash.value(&currency)?;
            hash.rows(
                "dvol",
                loaded
                    .dvol
                    .iter()
                    .map(|row| (row.at, row.close_e8, row.available_at)),
            )?;
            hash.rows(
                "gamma",
                loaded.gamma.iter().map(|row| {
                    (
                        row.snapshot_at,
                        row.available_at,
                        row.gex_total_e8,
                        row.call_wall,
                        row.put_wall,
                    )
                }),
            )?;
        }
        Ok(hash.finish())
    }
}

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Manifest {
        rule: "options context",
        detail: detail.to_string(),
    }
}

fn read_optional(path: &Path) -> Result<Option<Vec<u8>>, ReplayError> {
    if !path.exists() {
        return Ok(None);
    }
    std::fs::read(path)
        .map(Some)
        .map_err(|source| ReplayError::Io {
            path: path.to_path_buf(),
            source,
        })
}

fn load_dvol(
    root: &Path,
    currency: &str,
    window_end: i64,
) -> Result<Vec<DvolObservation>, ReplayError> {
    let Some(bytes) = read_optional(&root.join(OPTIONS_DIR).join(dvol_file(currency)))? else {
        return Ok(Vec::new());
    };
    let doc: DvolDoc = serde_json::from_slice(&bytes)?;
    if doc.schema != DVOL_SCHEMA {
        return Err(refuse(format!("dvol schema {:?}", doc.schema)));
    }
    if doc.currency != currency {
        return Err(refuse(format!(
            "dvol currency {:?} in {} file",
            doc.currency, currency
        )));
    }
    let rows: Vec<DvolObservation> = doc
        .rows
        .into_iter()
        .filter(|row| row.at_us <= window_end)
        .map(|row| {
            let closed = row
                .at_us
                .checked_add(DVOL_BAR_US)
                .ok_or_else(|| refuse(format!("{currency} dvol row time overflows")))?;
            Ok(DvolObservation {
                at: Ts(row.at_us),
                close_e8: row.close_e8,
                available_at: Ts(closed),
            })
        })
        .collect::<Result<_, ReplayError>>()?;
    validate_dvol_series(&rows)
        .map_err(|index| refuse(format!("{currency} dvol breaks order at row {index}")))?;
    Ok(rows)
}

fn load_gamma(
    root: &Path,
    currency: &str,
    window_end: i64,
) -> Result<Vec<GammaSnapshot>, ReplayError> {
    let Some(bytes) = read_optional(&root.join(OPTIONS_DIR).join(gamma_file(currency)))? else {
        return Ok(Vec::new());
    };
    let doc: GammaDoc = serde_json::from_slice(&bytes)?;
    if doc.schema != GAMMA_SCHEMA {
        return Err(refuse(format!("gamma schema {:?}", doc.schema)));
    }
    let mut rows: Vec<GammaSnapshot> = doc
        .rows
        .into_iter()
        .filter(|row| row.currency == currency && row.snapshot_at_us <= window_end)
        .map(|row| GammaSnapshot {
            snapshot_at: Ts(row.snapshot_at_us),
            available_at: Ts(row.snapshot_at_us),
            gex_total_e8: row.gex_total_e8,
            call_wall: row.call_wall_e8.map(Px),
            put_wall: row.put_wall_e8.map(Px),
        })
        .collect();
    rows.sort_by_key(|row| row.snapshot_at);
    for index in 1..rows.len() {
        if rows[index].snapshot_at <= rows[index - 1].snapshot_at {
            return Err(refuse(format!(
                "{currency} gamma breaks order at row {index}"
            )));
        }
    }
    Ok(rows)
}

pub(super) fn compute_digest(btc: &LoadedCurrency, eth: &LoadedCurrency) -> Result<Digest32, ReplayError> {
    type DvolRow = (i64, i64);
    type GammaRow = (i64, i64, Option<i64>, Option<i64>);
    let dvol_rows = |c: &LoadedCurrency| -> Vec<DvolRow> {
        c.dvol.iter().map(|o| (o.at.0, o.close_e8)).collect()
    };
    let gamma_rows = |c: &LoadedCurrency| -> Vec<GammaRow> {
        c.gamma
            .iter()
            .map(|g| {
                (
                    g.snapshot_at.0,
                    g.gex_total_e8,
                    g.call_wall.map(|p| p.0),
                    g.put_wall.map(|p| p.0),
                )
            })
            .collect()
    };
    let payload = (
        ("BTC", dvol_rows(btc), gamma_rows(btc)),
        ("ETH", dvol_rows(eth), gamma_rows(eth)),
    );
    Ok(canonical_digest(ARTIFACT_TAG, &payload)?)
}

/// What the fingerprint pins of the options inputs (artifact digest and the vol-regime constants).
#[derive(Debug, Clone, Serialize)]
pub struct OptionsIdentity {
    pub artifact: Option<String>,
    pub vol_regime_window: usize,
    pub vol_regime_min_samples: usize,
}

impl OptionsContext {
    /// The options inputs `switches` read for the run window ending at `window_end` (module doc).
    pub fn load(
        lake_root: &Path,
        switches: ContextSwitches,
        window_end: i64,
    ) -> Result<OptionsContext, ReplayError> {
        if !switches.options_context {
            return Ok(OptionsContext::default());
        }
        let btc = LoadedCurrency {
            dvol: load_dvol(lake_root, "BTC", window_end)?,
            gamma: load_gamma(lake_root, "BTC", window_end)?,
        };
        let eth = LoadedCurrency {
            dvol: load_dvol(lake_root, "ETH", window_end)?,
            gamma: load_gamma(lake_root, "ETH", window_end)?,
        };
        let digest = Some(compute_digest(&btc, &eth)?);
        Ok(OptionsContext { btc, eth, digest })
    }

    fn currency(&self, symbol: Symbol) -> Option<&LoadedCurrency> {
        match currency_of(symbol)? {
            "BTC" => Some(&self.btc),
            "ETH" => Some(&self.eth),
            _ => None,
        }
    }

    /// The vol regime `symbol` reads at `at` (module doc); `None` = off, not BTC/ETH, or UNKNOWN.
    pub fn read_vol_regime(&self, symbol: Symbol, at: Ts) -> Option<DvolRegime> {
        let series = &self.currency(symbol)?.dvol;
        evaluate_vol_regime(series, at, &VolRegimePolicy::INITIAL)
    }

    /// D-64 score regime (`kernel::campaign::entry::external::compute_dvol_change`): the loaded DVOL rows of
    /// `symbol`, ascending; empty with the switch off or for a symbol other than BTC/ETH. The caller applies PIT.
    pub fn read_dvol_series(&self, symbol: Symbol) -> &[DvolObservation] {
        match self.currency(symbol) {
            Some(loaded) => loaded.dvol.as_slice(),
            None => &[],
        }
    }

    /// The newest GEX snapshot `symbol` reads at/before `at` (module doc, forward-only); `None` = off, not
    /// BTC/ETH, or no snapshot collected yet.
    pub fn read_gamma(&self, symbol: Symbol, at: Ts) -> Option<GammaSnapshot> {
        let series = &self.currency(symbol)?.gamma;
        let end = series.partition_point(|snapshot| snapshot.available_at <= at);
        series[..end].last().copied()
    }

    /// Fingerprint section (module doc); `artifact: None` with the switch off.
    pub fn identity(&self) -> OptionsIdentity {
        let policy = VolRegimePolicy::INITIAL;
        OptionsIdentity {
            artifact: self.digest.map(|d| d.to_hex()),
            vol_regime_window: policy.window,
            vol_regime_min_samples: policy.min_samples,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::symbol::Symbol;
    use tempfile::TempDir;

    type TestResult = Result<(), Box<dyn std::error::Error>>;

    fn write(root: &Path, relative: &str, body: &str) -> Result<(), std::io::Error> {
        std::fs::create_dir_all(root.join(OPTIONS_DIR))?;
        std::fs::write(root.join(relative), body)
    }

    fn dvol_body(currency: &str, rows: &[(i64, i64)]) -> String {
        let rows_json: Vec<String> = rows
            .iter()
            .map(|(at, close)| format!(r#"{{"at_us":{at},"open_e8":{close},"high_e8":{close},"low_e8":{close},"close_e8":{close}}}"#))
            .collect();
        format!(
            r#"{{"schema":"{DVOL_SCHEMA}","currency":"{currency}","rows":[{}]}}"#,
            rows_json.join(",")
        )
    }

    #[test]
    fn missing_files_are_empty_not_a_boot_failure() -> TestResult {
        let dir = TempDir::new()?;
        let ctx = OptionsContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000_000_000)?;
        assert_eq!(ctx.read_vol_regime(Symbol::BTC, Ts(0)), None);
        assert_eq!(ctx.read_gamma(Symbol::BTC, Ts(0)), None);
        assert!(ctx.identity().artifact.is_some()); // switch on, empty rows still digest
        Ok(())
    }

    #[test]
    fn switch_off_reads_nothing_and_has_no_identity() -> TestResult {
        let dir = TempDir::new()?;
        write(
            dir.path(),
            "options/dvol_btc.v1.json",
            &dvol_body("BTC", &[(0, 40 * 100_000_000)]),
        )?;
        let mut switches = ContextSwitches::V3_INITIAL;
        switches.options_context = false;
        let ctx = OptionsContext::load(dir.path(), switches, 1_000)?;
        assert_eq!(ctx.read_vol_regime(Symbol::BTC, Ts(0)), None);
        assert_eq!(ctx.identity().artifact, None);
        Ok(())
    }

    #[test]
    fn a_non_btc_eth_symbol_always_reads_none() -> TestResult {
        let dir = TempDir::new()?;
        write(
            dir.path(),
            "options/dvol_btc.v1.json",
            &dvol_body("BTC", &[(0, 40 * 100_000_000)]),
        )?;
        let ctx = OptionsContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        assert_eq!(ctx.read_vol_regime(Symbol::SOL, Ts(0)), None);
        assert_eq!(ctx.read_gamma(Symbol::SOL, Ts(0)), None);
        Ok(())
    }

    #[test]
    fn a_row_after_the_window_end_is_never_loaded() -> TestResult {
        let dir = TempDir::new()?;
        write(
            dir.path(),
            "options/dvol_btc.v1.json",
            &dvol_body("BTC", &[(100, 40 * 100_000_000), (5_000, 90 * 100_000_000)]),
        )?;
        let ctx = OptionsContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        // Only the first row is loaded; a lone reading well inside its own window is UNKNOWN (too few samples)
        // rather than crashing — the loader itself is the property under test (window cut), covered indirectly
        // by identity() changing between the two window ends.
        let identity_short = ctx.identity();
        let ctx_full = OptionsContext::load(dir.path(), ContextSwitches::V3_INITIAL, 10_000)?;
        assert_ne!(identity_short.artifact, ctx_full.identity().artifact);
        Ok(())
    }

    /// v61 review #9b: a DVOL candle stamped at its open is available only at its close.
    #[test]
    fn a_dvol_candle_is_available_at_its_close() -> TestResult {
        let dir = TempDir::new()?;
        write(
            dir.path(),
            "options/dvol_btc.v1.json",
            &dvol_body("BTC", &[(100, 40 * 100_000_000)]),
        )?;
        let ctx = OptionsContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        let row = ctx.read_dvol_series(Symbol::BTC)[0];
        assert_eq!((row.at, row.available_at), (Ts(100), Ts(100 + DVOL_BAR_US)));
        Ok(())
    }

    #[test]
    fn gamma_reads_the_newest_snapshot_at_or_before_at() -> TestResult {
        let dir = TempDir::new()?;
        let gamma_doc = format!(
            r#"{{"schema":"{GAMMA_SCHEMA}","rows":[
                {{"snapshot_at_us":100,"currency":"BTC","spot_e8":1,"gex_total_e8":1,"gamma_notional_total_e8":1,
                  "sign_convention":"dealer_long_call_short_put","gamma_flip_level_e8":null,"max_pain_e8":null,
                  "max_pain_expiry_tenor_years_e8":null,"call_wall_e8":9000000000000,"put_wall_e8":null,
                  "walls":[],"instrument_count":1,"expiry_count":1}},
                {{"snapshot_at_us":200,"currency":"BTC","spot_e8":1,"gex_total_e8":-1,"gamma_notional_total_e8":1,
                  "sign_convention":"dealer_long_call_short_put","gamma_flip_level_e8":null,"max_pain_e8":null,
                  "max_pain_expiry_tenor_years_e8":null,"call_wall_e8":null,"put_wall_e8":6000000000000,
                  "walls":[],"instrument_count":1,"expiry_count":1}}
            ]}}"#
        );
        write(dir.path(), "options/gamma_btc.v1.json", &gamma_doc)?;
        let ctx = OptionsContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        assert_eq!(ctx.read_gamma(Symbol::BTC, Ts(50)), None);
        assert_eq!(
            ctx.read_gamma(Symbol::BTC, Ts(150)).map(|g| g.gex_total_e8),
            Some(1)
        );
        assert_eq!(
            ctx.read_gamma(Symbol::BTC, Ts(250)).map(|g| g.gex_total_e8),
            Some(-1)
        );
        Ok(())
    }
}
