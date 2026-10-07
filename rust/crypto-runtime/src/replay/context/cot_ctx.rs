//! I47 A7 CFTC TFF reader. Validate source order by (release_at, as_of, market_code),
//! allowing two markets at one release. Sum base-unit positions in memory per as_of;
//! missing codes produce an explicit Unknown week, never previous-week forward-fill.
use super::axis_artifact::{LoadedAxis, read_document, refuse};
use crate::replay::ReplayError;
use crypto_domain::ids::canonical_digest;
use crypto_domain::num::{Dur, E8, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::days_from_civil;
use crypto_scenario::cot_ctx::{CotPolicy, CotWeek, evaluate_cot};
use crypto_scenario::data_axes::AxisReading;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::Path;

pub const SCHEMA: &str = "crypto.v3.cftc_tff.v1";
#[derive(Debug, Deserialize, Serialize)]
struct MarketRow {
    as_of: String,
    market_code: String,
    release_at_us: i64,
    available_at_us: i64,
    open_interest_base_e8: i64,
    lev_money_long_base_e8: i64,
    lev_money_short_base_e8: i64,
    provenance: String,
}
fn read_day(text: &str) -> Option<i64> {
    if text.len() != 10 || text.as_bytes()[4] != b'-' || text.as_bytes()[7] != b'-' {
        return None;
    }
    let parts: Vec<&str> = text.split('-').collect();
    if parts.len() != 3 {
        return None;
    }
    days_from_civil(
        parts[0].parse().ok()?,
        parts[1].parse().ok()?,
        parts[2].parse().ok()?,
    )
    .ok()?
    .checked_mul(Dur::DAY.0)
}
fn validate_market(row: &MarketRow, codes: &[&str]) -> bool {
    let counts = [row.lev_money_long_base_e8, row.lev_money_short_base_e8];
    read_day(&row.as_of).is_some_and(|day| day <= row.release_at_us)
        && row.available_at_us >= row.release_at_us
        && codes.contains(&row.market_code.as_str())
        && row.open_interest_base_e8 >= 0
        && counts
            .iter()
            .all(|q| *q >= 0 && *q <= row.open_interest_base_e8)
        && matches!(row.provenance.as_str(), "A_OBSERVED" | "B_RECONSTRUCTED")
}
fn market_key(row: &MarketRow) -> (i64, &str, &str) {
    (row.release_at_us, &row.as_of, &row.market_code)
}
fn build_week(rows: &[&MarketRow], codes: &[&str]) -> Result<CotWeek, ReplayError> {
    let first = rows.first().ok_or_else(|| refuse("empty COT week"))?;
    let release = rows
        .iter()
        .map(|r| r.release_at_us)
        .max()
        .ok_or_else(|| refuse("COT release"))?;
    let available = rows
        .iter()
        .map(|r| r.available_at_us)
        .max()
        .ok_or_else(|| refuse("COT admission"))?;
    let mut oi = 0i128;
    let mut net = 0i128;
    for row in rows {
        oi = oi
            .checked_add(i128::from(row.open_interest_base_e8))
            .ok_or_else(|| refuse("COT OI overflow"))?;
        net = net
            .checked_add(
                i128::from(row.lev_money_long_base_e8) - i128::from(row.lev_money_short_base_e8),
            )
            .ok_or_else(|| refuse("COT net overflow"))?;
    }
    let complete = codes
        .iter()
        .all(|code| rows.iter().any(|r| r.market_code == *code));
    let net_oi_e8 = if complete && oi > 0 {
        Some(
            i64::try_from(
                net.checked_mul(i128::from(E8))
                    .ok_or_else(|| refuse("COT ratio overflow"))?
                    / oi,
            )
            .map_err(|_| refuse("COT ratio range"))?,
        )
    } else {
        None
    };
    Ok(CotWeek {
        as_of_us: read_day(&first.as_of).ok_or_else(|| refuse("COT date"))?,
        release_at_us: release,
        available_at_us: available,
        net_oi_e8,
    })
}
pub type CotSeries = LoadedAxis<CotWeek>;
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct CotContext {
    pub(super) series: BTreeMap<Symbol, CotSeries>,
}
impl CotContext {
    pub fn capture_snapshot_identity(
        &self,
    ) -> Result<crypto_domain::ids::Digest32, crypto_domain::error::ContractError> {
        let mut hash =
            super::immutable_identity::SemanticHasher::new("crypto.v3.CotContextSemantic.v1");
        hash.value(&CotPolicy::INITIAL)?;
        hash.value(&self.series.len())?;
        for (symbol, series) in &self.series {
            hash.value(symbol)?;
            // The loader discards source market contributions/grade after deriving weeks.
            // Retain that source commitment AND hash actual mutable loaded week semantics.
            hash.value(&series.digest)?;
            hash.rows("weeks", &series.rows)?;
        }
        Ok(hash.finish())
    }

    pub const EMPTY: Self = Self {
        series: BTreeMap::new(),
    };
    pub fn load(root: &Path, window_end: i64) -> Result<Self, ReplayError> {
        Self::load_for_symbols(root, window_end, &crypto_domain::symbol::CORE_SYMBOLS)
    }
    pub fn load_for_symbols(
        root: &Path,
        window_end: i64,
        symbols: &[Symbol],
    ) -> Result<Self, ReplayError> {
        let policy = CotPolicy::INITIAL;
        let mut series = BTreeMap::new();
        for (symbol, code, codes) in [
            (Symbol::BTC, "BTC", policy.btc_codes),
            (Symbol::ETH, "ETH", policy.eth_codes),
        ] {
            if !symbols.contains(&symbol) {
                continue;
            }
            let path = root.join(format!(
                "positioning/cftc_tff_{}.v1.json",
                code.to_lowercase()
            ));
            let doc = read_document::<MarketRow>(&path, SCHEMA, Some(code))?;
            let mut keys = std::collections::BTreeSet::new();
            for (index, row) in doc.rows.iter().enumerate() {
                if !validate_market(row, &codes)
                    || !keys.insert((&row.as_of, &row.market_code))
                    || (index > 0 && market_key(row) <= market_key(&doc.rows[index - 1]))
                {
                    return Err(refuse(format!("{code} invalid/unordered COT row {index}")));
                }
            }
            let visible: Vec<&MarketRow> = doc
                .rows
                .iter()
                .filter(|r| r.available_at_us <= window_end)
                .collect();
            let mut groups: BTreeMap<&str, Vec<&MarketRow>> = BTreeMap::new();
            for row in &visible {
                groups.entry(&row.as_of).or_default().push(row);
            }
            let mut weeks: Vec<CotWeek> = groups
                .values()
                .map(|r| build_week(r, &codes))
                .collect::<Result<_, _>>()?;
            weeks.sort_by_key(|w| w.release_at_us);
            if weeks
                .windows(2)
                .any(|p| p[1].release_at_us <= p[0].release_at_us)
            {
                return Err(refuse(format!("{code} duplicate COT release")));
            }
            // Pin the published SOURCE rows too: both market contributions, admission and grade.
            let digest =
                canonical_digest("crypto.v3.I47CotArtifact.v1", &(SCHEMA, code, &visible))?;
            series.insert(
                symbol,
                LoadedAxis {
                    rows: weeks,
                    digest,
                },
            );
        }
        Ok(Self { series })
    }
    pub fn read(&self, symbol: Symbol, at: Ts) -> Option<AxisReading> {
        evaluate_cot(&self.series.get(&symbol)?.rows, at, &CotPolicy::INITIAL)
    }
    pub fn rows(&self, symbol: Symbol) -> &[CotWeek] {
        self.series
            .get(&symbol)
            .map_or(&[], |series| series.rows.as_slice())
    }
    pub fn digests(&self) -> Vec<String> {
        self.series.values().map(|s| s.digest.to_hex()).collect()
    }
}
