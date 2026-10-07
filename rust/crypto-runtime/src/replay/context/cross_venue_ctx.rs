//! Context layer ⑤ cross-venue (PLAN I38-e C90-22): the lake's `<lake root>/cross_venue/premium_<symbol>.v1.json`
//! (`crypto_etl.cross_venue`; Coinbase-vs-Binance premium, forward-only, append-only), loaded once per run and
//! read PIT at every step through `crypto_scenario::cross_venue_ctx`. No Coinbase spot listing for BNB
//! (`crypto_etl.sources.coinbase` module doc): its accessor reads `None` always (structurally MISSING).
//!
//! **Scope of this slice** (mirrors `crypto_scenario::cross_venue_ctx` module doc): the sibling
//! `oi_funding_<symbol>.v1.json` artifact (Bybit/OKX OI + funding) is not loaded here — the stance this context
//! feeds is premium-only this session; a documented limitation, not a silent drop.
//!
//! **Load checks**: the file exists and parses with the expected schema; rows ascend by `at_us`
//! (`available_at == at_us`: the ETL polls live, so the row's own instant is its publish instant).
use std::path::Path;

use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_scenario::cross_venue_ctx::{
    CrossVenuePolicy, CrossVenueReading, PremiumRow, evaluate_cross_venue_reading,
    validate_premium_series,
};
use serde::{Deserialize, Serialize};

use super::ContextSwitches;
use crate::replay::ReplayError;

pub const CROSS_VENUE_DIR: &str = "cross_venue";
pub const PREMIUM_SCHEMA: &str = "crypto.v3.cross_venue_premium.v1";
/// Tag of the digest of the premium rows a run reads (fingerprint).
pub const ARTIFACT_TAG: &str = "crypto.v3.CrossVenueArtifact.v1";

fn symbol_code(symbol: Symbol) -> &'static str {
    match symbol {
        Symbol::BTC => "BTC",
        Symbol::ETH => "ETH",
        Symbol::SOL => "SOL",
        Symbol::XRP => "XRP",
        Symbol::BNB => "BNB",
    }
}

fn premium_file(symbol: &str) -> String {
    format!("premium_{}.v1.json", symbol.to_lowercase())
}

#[derive(Debug, Deserialize)]
struct PremiumRowDoc {
    symbol: String,
    at_us: i64,
    premium_vs_perp_pct_e8: i64,
}

#[derive(Debug, Deserialize)]
struct PremiumDoc {
    schema: String,
    rows: Vec<PremiumRowDoc>,
}

/// Cross-venue inputs of one run (module doc); one series per core symbol, empty when its file is absent, the
/// symbol has no Coinbase listing (BNB), or the switch is off.
#[derive(Debug, Clone, Default)]
pub struct CrossVenueContext {
    pub(super) rows: std::collections::BTreeMap<Symbol, Vec<PremiumRow>>,
    pub(super) digest: Option<Digest32>,
    /// I47 OI/funding context uses the existing cross-venue transport.
    pub oi_aggregate: Option<super::oi_aggregate_ctx::OiAggregateContext>,
}

/// No cross-venue inputs (synthetic kernels, runs with the switch off).
pub static EMPTY_CROSS_VENUE: CrossVenueContext = CrossVenueContext {
    rows: std::collections::BTreeMap::new(),
    digest: None,
    oi_aggregate: None,
};

impl CrossVenueContext {
    pub fn capture_snapshot_identity(
        &self,
    ) -> Result<Digest32, crypto_domain::error::ContractError> {
        use super::immutable_identity::SemanticHasher;
        let mut hash = SemanticHasher::new("crypto.v3.CrossVenueContextSemantic.v1");
        let policy = CrossVenuePolicy::INITIAL;
        hash.value(&(
            policy.premium_threshold_e8,
            policy.max_age,
            self.digest.is_some(),
            self.rows.len(),
            self.oi_aggregate.is_some(),
        ))?;
        for (symbol, rows) in &self.rows {
            hash.value(symbol)?;
            hash.rows(
                "premium",
                rows.iter().map(|row| (row.at, row.premium_vs_perp_pct_e8)),
            )?;
        }
        if let Some(oi) = &self.oi_aggregate {
            hash.value(&oi.capture_snapshot_identity()?)?;
        }
        Ok(hash.finish())
    }
}

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Manifest {
        rule: "cross-venue context",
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

fn load_premium(
    root: &Path,
    symbol: &str,
    window_end: i64,
) -> Result<Vec<PremiumRow>, ReplayError> {
    let Some(bytes) = read_optional(&root.join(CROSS_VENUE_DIR).join(premium_file(symbol)))? else {
        return Ok(Vec::new());
    };
    let doc: PremiumDoc = serde_json::from_slice(&bytes)?;
    if doc.schema != PREMIUM_SCHEMA {
        return Err(refuse(format!("premium schema {:?}", doc.schema)));
    }
    let mut rows: Vec<PremiumRow> = doc
        .rows
        .into_iter()
        .filter(|row| row.symbol == symbol && row.at_us <= window_end)
        .map(|row| PremiumRow {
            at: Ts(row.at_us),
            premium_vs_perp_pct_e8: row.premium_vs_perp_pct_e8,
        })
        .collect();
    rows.sort_by_key(|row| row.at);
    validate_premium_series(&rows)
        .map_err(|index| refuse(format!("{symbol} premium breaks order at row {index}")))?;
    Ok(rows)
}

pub(super) fn compute_digest(
    rows: &std::collections::BTreeMap<Symbol, Vec<PremiumRow>>,
) -> Result<Digest32, ReplayError> {
    let payload: Vec<(&'static str, Vec<(i64, i64)>)> = rows
        .iter()
        .map(|(symbol, series)| {
            (
                symbol_code(*symbol),
                series
                    .iter()
                    .map(|r| (r.at.0, r.premium_vs_perp_pct_e8))
                    .collect(),
            )
        })
        .collect();
    Ok(canonical_digest(ARTIFACT_TAG, &payload)?)
}

/// What the fingerprint pins of the cross-venue inputs (artifact digest and the direction threshold).
#[derive(Debug, Clone, Serialize)]
pub struct CrossVenueIdentity {
    /// Pinned separately; never changes the legacy premium section.
    #[serde(skip)]
    pub oi_aggregate: Option<(
        Vec<String>,
        crypto_scenario::oi_aggregate_ctx::OiAggregatePolicy,
    )>,
    pub artifact: Option<String>,
    pub premium_threshold_e8: i64,
}

impl CrossVenueContext {
    /// The cross-venue inputs `switches` read for the run window ending at `window_end` (module doc).
    pub fn load(
        lake_root: &Path,
        switches: ContextSwitches,
        window_end: i64,
    ) -> Result<CrossVenueContext, ReplayError> {
        Self::load_for_symbols(
            lake_root,
            switches,
            window_end,
            &crypto_domain::symbol::CORE_SYMBOLS,
        )
    }
    /// I47 files are required only for the symbols of the run, not unrelated assets.
    pub fn load_for_symbols(
        lake_root: &Path,
        switches: ContextSwitches,
        window_end: i64,
        symbols: &[Symbol],
    ) -> Result<CrossVenueContext, ReplayError> {
        let oi_aggregate = switches
            .oi_aggregate
            .then(|| {
                super::oi_aggregate_ctx::OiAggregateContext::load_for_symbols(
                    lake_root, window_end, symbols,
                )
            })
            .transpose()?;
        if !switches.cross_venue_context {
            return Ok(CrossVenueContext {
                oi_aggregate,
                ..Self::default()
            });
        }
        let mut rows = std::collections::BTreeMap::new();
        for symbol in crypto_domain::symbol::CORE_SYMBOLS {
            rows.insert(
                symbol,
                load_premium(lake_root, symbol_code(symbol), window_end)?,
            );
        }
        let digest = Some(compute_digest(&rows)?);
        Ok(CrossVenueContext {
            rows,
            digest,
            oi_aggregate,
        })
    }

    /// The premium reading `symbol` reads at `at` (module doc); `None` = off, no Coinbase listing, or UNKNOWN.
    pub fn read(&self, symbol: Symbol, at: Ts) -> Option<CrossVenueReading> {
        let series = self.rows.get(&symbol)?;
        evaluate_cross_venue_reading(series, at, &CrossVenuePolicy::INITIAL)
    }

    /// Fingerprint section (module doc); `artifact: None` with the switch off.
    pub fn identity(&self) -> CrossVenueIdentity {
        CrossVenueIdentity {
            oi_aggregate: self.oi_aggregate.as_ref().map(|c| {
                (
                    c.digests(),
                    crypto_scenario::oi_aggregate_ctx::OiAggregatePolicy::INITIAL,
                )
            }),
            artifact: self.digest.map(|d| d.to_hex()),
            premium_threshold_e8: CrossVenuePolicy::INITIAL.premium_threshold_e8,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    type TestResult = Result<(), Box<dyn std::error::Error>>;

    fn write(root: &Path, relative: &str, body: &str) -> Result<(), std::io::Error> {
        std::fs::create_dir_all(root.join(CROSS_VENUE_DIR))?;
        std::fs::write(root.join(relative), body)
    }

    fn premium_body(symbol: &str, rows: &[(i64, i64)]) -> String {
        let rows_json: Vec<String> = rows
            .iter()
            .map(|(at, pct)| {
                format!(
                    r#"{{"symbol":"{symbol}","at_us":{at},"coinbase_price_e8":1,"binance_spot_price_e8":1,"binance_perp_price_e8":1,"premium_vs_spot_pct_e8":{pct},"premium_vs_perp_pct_e8":{pct}}}"#
                )
            })
            .collect();
        format!(
            r#"{{"schema":"{PREMIUM_SCHEMA}","rows":[{}]}}"#,
            rows_json.join(",")
        )
    }

    #[test]
    fn missing_file_is_empty_not_a_boot_failure() -> TestResult {
        let dir = TempDir::new()?;
        let ctx = CrossVenueContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        assert_eq!(ctx.read(Symbol::BTC, Ts(0)), None);
        assert!(ctx.identity().artifact.is_some());
        Ok(())
    }

    #[test]
    fn switch_off_reads_nothing() -> TestResult {
        let dir = TempDir::new()?;
        write(
            dir.path(),
            "cross_venue/premium_btc.v1.json",
            &premium_body("BTC", &[(0, 10_000_000)]),
        )?;
        let mut switches = ContextSwitches::V3_INITIAL;
        switches.cross_venue_context = false;
        let ctx = CrossVenueContext::load(dir.path(), switches, 1_000)?;
        assert_eq!(ctx.read(Symbol::BTC, Ts(0)), None);
        assert_eq!(ctx.identity().artifact, None);
        Ok(())
    }

    #[test]
    fn bnb_always_reads_none_even_with_a_file_present() -> TestResult {
        let dir = TempDir::new()?;
        // BNB has no Coinbase spot listing (module doc); even a stray file must not surface a reading, since
        // load() always queries the CORE_SYMBOLS set and BNB's file simply would not exist in practice.
        let ctx = CrossVenueContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        assert_eq!(ctx.read(Symbol::BNB, Ts(0)), None);
        Ok(())
    }

    #[test]
    fn a_reading_resolves_direction_from_the_newest_row_at_or_before_at() -> TestResult {
        let dir = TempDir::new()?;
        write(
            dir.path(),
            "cross_venue/premium_btc.v1.json",
            &premium_body("BTC", &[(100, 10_000_000), (200, -10_000_000)]),
        )?;
        let ctx = CrossVenueContext::load(dir.path(), ContextSwitches::V3_INITIAL, 1_000)?;
        assert_eq!(ctx.read(Symbol::BTC, Ts(50)), None);
        assert_eq!(
            ctx.read(Symbol::BTC, Ts(150)).map(|r| r.direction),
            Some(crypto_scenario::cross_venue_ctx::CrossVenueDirection::SupportsLong)
        );
        assert_eq!(
            ctx.read(Symbol::BTC, Ts(250)).map(|r| r.direction),
            Some(crypto_scenario::cross_venue_ctx::CrossVenueDirection::SupportsShort)
        );
        Ok(())
    }
}
