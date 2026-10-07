//! Context layer ③ (PLAN I38-c C90-18 · C90-19): the lake's macro artifacts under `<lake root>/macro/`, loaded once
//! per run and read PIT at every step through the pure functions of `crypto_scenario::macro_ctx`.
//!
//! - `macro_calendar.v1.json` (`crypto_etl macro calendar`; registry R11 "거시 달력", ARCHITECTURE §10-2 row
//!   "거시 달력·vintage → 레이크 macro"): scheduled CPI · NFP · PCE · FOMC releases → the D-30 windows (book tag
//!   `EVENT_WINDOW`, campaign increase block, working increase orders cancelled; STATE-05 · MGMT-07 · EXEC-00).
//! - `us_macro_daily.v1.json` (`crypto_etl macro daily`; registry R14): first releases of SP500 · VIXCLS · DGS10 ·
//!   DTWEXBGS → the macro regime (card evidence `MACRO_REGIME`, record only).
//! - `macro_surprise.v1.json` (`crypto_etl macro expectation|actual|surprise`; registry R15, PLAN I38-f): CPI ·
//!   core PCE · NFP · FOMC `z` vs the Kalshi `MARKET_IMPLIED` reading, already resolved to a direction at ETL time
//!   (STRATEGY §18-0 2) → the card evidence item `MACRO_SURPRISE` while the release is inside its post-release
//!   window (record only). `UNMEASURED` rows are never loaded (I13).
//!
//! **Load checks (a refusal stops the run — STATE-05's boot failure on a missing calendar):** the file exists and
//! parses; every event kind is one of the four; every `release_at_us` equals its ET wall time converted by the US
//! daylight rule (`crypto_scenario::macro_ctx::eastern`); events ascend and each is known before its window opens;
//! the calendar coverage contains the run window (outside it "no event" would be a laundered unknown, I13); every
//! series ascends by day with non-decreasing `available_at`. Rows available after the run end are dropped at load
//! (nothing past the window is even held), and so are rows that cannot touch the window: events whose window ended
//! before the run start, daily rows older than [`DAILY_LOOKBACK`] before it. The fingerprint pins a digest of the rows
//! kept (not of the file): extending the artifacts forward or backward leaves a run's identity unchanged, a changed
//! row the run reads does not.
//!
//! **Broad dollar splice**: DTWEXBGS has no ALFRED first releases before 2019-02; before its first observation day the
//! pre-2020 index DTWEXB is read (segment 0), then DTWEXBGS (segment 1). The regime never computes a change across the
//! two (`crypto_scenario::macro_ctx::regime`): the 20 observations after the splice are UNKNOWN.
use std::path::Path;

use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::days_from_civil;
use crypto_scenario::macro_ctx::{
    DailyObservation, EventWindowPolicy, MacroDailySet, MacroEventKind, MacroRegime,
    MacroSeriesKind, MacroSurprise, RegimePolicy, ScheduledMacroEvent, SurpriseDirection,
    SurprisePolicy, SurpriseRow, eastern_to_utc, evaluate_active_surprise, evaluate_active_windows,
    evaluate_macro_regime, validate_calendar, validate_series, validate_surprise_series,
};
use crypto_scenario::tags::MacroWindow;
use serde::{Deserialize, Serialize};

use super::ContextSwitches;
use crate::replay::ReplayError;

pub const MACRO_DIR: &str = "macro";
pub const CALENDAR_FILE: &str = "macro_calendar.v1.json";
pub const DAILY_FILE: &str = "us_macro_daily.v1.json";
pub const CALENDAR_SCHEMA: &str = "crypto.v3.macro_calendar.v1";
/// Pre-2020 broad dollar index (spliced before DTWEXBGS, `crypto_etl.macro_daily`).
pub const LEGACY_DOLLAR: &str = "DTWEXB";
/// Daily rows kept before the run start: the regime reads at most 200 observations back (plus publication lags);
/// 400 calendar days hold ≥ 275 weekdays. Rows older than this cannot change a reading in the run, so they are not
/// held and not in the fingerprint (a backward extension of the artifact leaves later runs' identities unchanged).
/// `# unverified initial`.
pub const DAILY_LOOKBACK: Dur = Dur(400 * Dur::DAY.0);
pub const DAILY_SCHEMA: &str = "crypto.v3.us_macro_daily.v1";
/// Tag of the digest of the macro rows a run reads (fingerprint).
pub const ARTIFACT_TAG: &str = "crypto.v3.MacroArtifact.v1";
pub const SURPRISE_FILE: &str = "macro_surprise.v1.json";
pub const SURPRISE_SCHEMA: &str = "crypto.v3.macro_surprise.v1";
/// Surprise rows kept before the run start: a release older than the post-release window cannot answer any
/// step in the run, so it is not held (module docs "Load checks").
pub const SURPRISE_LOOKBACK: Dur = SurprisePolicy::INITIAL.post_release_horizon;

#[derive(Debug, Deserialize)]
struct CoverageDoc {
    start_us: i64,
    end_us: i64,
}

#[derive(Debug, Deserialize)]
struct EventDoc {
    kind: String,
    date_et: String,
    time_et: String,
    release_at_us: i64,
    available_at_us: i64,
}

#[derive(Debug, Deserialize)]
struct CalendarDoc {
    schema: String,
    coverage: CoverageDoc,
    events: Vec<EventDoc>,
}

#[derive(Debug, Deserialize)]
struct SeriesDoc {
    id: String,
    observations: Vec<(String, i64, i64, Option<String>)>,
}

#[derive(Debug, Deserialize)]
struct DailyDoc {
    schema: String,
    series: Vec<SeriesDoc>,
}

/// The loaded calendar.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoadedCalendar {
    pub events: Vec<ScheduledMacroEvent>,
    pub coverage: (Ts, Ts),
    pub digest: Digest32,
}

/// The loaded daily series.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoadedDaily {
    pub set: MacroDailySet,
    pub digest: Digest32,
}

/// The loaded surprise rows.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoadedSurprise {
    pub rows: Vec<SurpriseRow>,
    pub digest: Digest32,
}

/// Macro inputs of one run (module docs); `None` parts are switched off.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MacroContext {
    pub calendar: Option<LoadedCalendar>,
    pub daily: Option<LoadedDaily>,
    pub surprise: Option<LoadedSurprise>,
    /// I47 global/slow context, sharing this run-level transport only; never macro windows.
    pub data_axes: super::data_axes::SlowDataContext,
}

/// The regime constants the fingerprint pins (`crypto_scenario::macro_ctx::RegimePolicy::INITIAL`).
#[derive(Debug, Clone, Copy, Serialize)]
pub struct RegimeConstants {
    pub trend_window: usize,
    pub vix_high_e8: i64,
    pub vix_low_e8: i64,
    pub change_window: usize,
    pub dollar_stress_bp: i64,
    pub rates_stress_bp: i64,
    pub max_age_days: i64,
    pub dollar_max_age_days: i64,
}

/// What the fingerprint pins of the macro inputs (artifact digests and the rule constants).
#[derive(Debug, Clone, Serialize)]
pub struct MacroIdentity {
    /// Pinned separately by kernel_identity; excluded from the legacy macro section.
    #[serde(skip)]
    pub data_axes: Option<super::data_axes::SlowDataIdentity>,
    pub calendar: Option<String>,
    /// D-30 minutes `(data before, data after, FOMC before, FOMC after)`.
    pub windows_min: Option<[i64; 4]>,
    pub daily: Option<String>,
    pub regime: Option<RegimeConstants>,
    pub surprise: Option<String>,
    /// Post-release evidence window, minutes (`SurprisePolicy::post_release_horizon`).
    pub surprise_horizon_min: Option<i64>,
}

/// No macro inputs (synthetic kernels, runs with every switch off).
pub static EMPTY_MACRO: MacroContext = MacroContext {
    calendar: None,
    daily: None,
    surprise: None,
    data_axes: super::data_axes::SlowDataContext::EMPTY,
};

impl MacroContext {
    pub fn capture_snapshot_identity(
        &self,
    ) -> Result<Digest32, crypto_domain::error::ContractError> {
        use super::immutable_identity::SemanticHasher;
        let mut hash = SemanticHasher::new("crypto.v3.MacroContextSemantic.v1");
        let windows = EventWindowPolicy::D30;
        let regime = RegimePolicy::INITIAL;
        hash.value(&(
            windows.data_before,
            windows.data_after,
            windows.fomc_before,
            windows.fomc_after,
        ))?;
        hash.value(&(
            regime.trend_window,
            regime.vix_high,
            regime.vix_low,
            regime.change_window,
            regime.dollar_stress_bp,
            regime.rates_stress_bp,
            regime.max_age,
            regime.dollar_max_age,
        ))?;
        hash.value(&SurprisePolicy::INITIAL.post_release_horizon)?;
        hash.value(&(
            self.calendar.is_some(),
            self.daily.is_some(),
            self.surprise.is_some(),
        ))?;
        if let Some(calendar) = &self.calendar {
            hash.value(&calendar.coverage)?;
            hash.rows(
                "events",
                calendar
                    .events
                    .iter()
                    .map(|row| (row.release_at, row.kind.code(), row.available_at)),
            )?;
        }
        if let Some(daily) = &self.daily {
            for (label, rows) in [
                ("sp500", &daily.set.sp500),
                ("vix", &daily.set.vix),
                ("ust10y", &daily.set.ust10y),
                ("dollar", &daily.set.dollar),
            ] {
                hash.rows(
                    label,
                    rows.iter()
                        .map(|row| (row.day, row.value, row.available_at, row.segment)),
                )?;
            }
        }
        if let Some(surprise) = &self.surprise {
            hash.rows(
                "surprise",
                surprise.rows.iter().map(|row| {
                    let direction = match row.direction {
                        SurpriseDirection::SupportsLong => "LONG",
                        SurpriseDirection::SupportsShort => "SHORT",
                        SurpriseDirection::Neutral => "NEUTRAL",
                        SurpriseDirection::Mixed => "MIXED",
                    };
                    (row.kind.code(), row.release_at, direction, row.z_e8)
                }),
            )?;
        }
        hash.value(&(
            self.data_axes.sentiment.is_some(),
            self.data_axes.liquidity.is_some(),
            self.data_axes.cot.is_some(),
        ))?;
        if let Some(sentiment) = &self.data_axes.sentiment {
            hash.value(&crypto_scenario::sentiment_ctx::SentimentPolicy::INITIAL)?;
            hash.rows("sentiment", &sentiment.rows)?;
        }
        if let Some(liquidity) = &self.data_axes.liquidity {
            hash.value(&crypto_scenario::liquidity_ctx::LiquidityPolicy::INITIAL)?;
            hash.rows("liquidity", &liquidity.rows)?;
        }
        if let Some(cot) = &self.data_axes.cot {
            hash.value(&cot.capture_snapshot_identity()?)?;
        }
        Ok(hash.finish())
    }
}

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Manifest {
        rule: "macro context",
        detail: detail.to_string(),
    }
}

fn read_artifact(path: &Path) -> Result<Vec<u8>, ReplayError> {
    std::fs::read(path).map_err(|source| ReplayError::Io {
        path: path.to_path_buf(),
        source,
    })
}

/// `(year, month, day)` of `YYYY-MM-DD`.
fn parse_date(text: &str) -> Option<(i64, u32, u32)> {
    let mut parts = text.split('-');
    let year = parts.next()?.parse().ok()?;
    let month = parts.next()?.parse().ok()?;
    let day = parts.next()?.parse().ok()?;
    parts.next().is_none().then_some((year, month, day))
}

fn parse_clock(text: &str) -> Option<u32> {
    let (hour, minute) = text.split_once(':')?;
    let (hour, minute): (u32, u32) = (hour.parse().ok()?, minute.parse().ok()?);
    (hour < 24 && minute < 60).then_some(hour * 60 + minute)
}

fn build_event(doc: &EventDoc) -> Result<ScheduledMacroEvent, String> {
    let kind = MacroEventKind::parse(&doc.kind).ok_or_else(|| format!("kind {:?}", doc.kind))?;
    let (y, m, d) = parse_date(&doc.date_et).ok_or_else(|| format!("date {:?}", doc.date_et))?;
    let minute = parse_clock(&doc.time_et).ok_or_else(|| format!("time {:?}", doc.time_et))?;
    let expected = eastern_to_utc(y, m, d, minute).map_err(|e| e.to_string())?;
    if expected.0 != doc.release_at_us {
        return Err(format!(
            "{} {} {} ET is {} µs UTC, the file says {}",
            doc.kind, doc.date_et, doc.time_et, expected.0, doc.release_at_us
        ));
    }
    Ok(ScheduledMacroEvent {
        release_at: Ts(doc.release_at_us),
        kind,
        available_at: Ts(doc.available_at_us),
    })
}

fn load_calendar(root: &Path, window: (i64, i64)) -> Result<LoadedCalendar, ReplayError> {
    let bytes = read_artifact(&root.join(MACRO_DIR).join(CALENDAR_FILE))?;
    let doc: CalendarDoc = serde_json::from_slice(&bytes)?;
    if doc.schema != CALENDAR_SCHEMA {
        return Err(refuse(format!("calendar schema {:?}", doc.schema)));
    }
    let coverage = (Ts(doc.coverage.start_us), Ts(doc.coverage.end_us));
    if window.0 < coverage.0.0 || window.1 > coverage.1.0 {
        return Err(refuse(format!(
            "run window [{}, {}) is outside the calendar coverage [{}, {})",
            window.0, window.1, coverage.0.0, coverage.1.0
        )));
    }
    let mut events = Vec::with_capacity(doc.events.len());
    for (index, event) in doc.events.iter().enumerate() {
        events.push(build_event(event).map_err(|e| refuse(format!("event {index}: {e}")))?);
    }
    validate_calendar(&events, &EventWindowPolicy::D30).map_err(refuse)?;
    let d30 = EventWindowPolicy::D30;
    let earliest_release = window
        .0
        .saturating_sub(d30.fomc_after.0.max(d30.data_after.0));
    events
        .retain(|event| event.available_at.0 <= window.1 && event.release_at.0 >= earliest_release);
    let rows: Vec<(i64, &str, i64)> = events
        .iter()
        .map(|e| (e.release_at.0, e.kind.code(), e.available_at.0))
        .collect();
    let digest = canonical_digest(ARTIFACT_TAG, &("calendar", rows))?;
    Ok(LoadedCalendar {
        events,
        coverage,
        digest,
    })
}

/// Rows of `doc` in file order, checked for day order and `available_at` monotonicity.
fn parse_series(doc: &SeriesDoc, segment: u8) -> Result<Vec<DailyObservation>, String> {
    let mut out = Vec::with_capacity(doc.observations.len());
    for (date, value, available_at, _vintage) in &doc.observations {
        let (y, m, d) = parse_date(date).ok_or_else(|| format!("{} date {date:?}", doc.id))?;
        let days = days_from_civil(y, m, d).map_err(|e| e.to_string())?;
        out.push(DailyObservation {
            day: Ts(days * Dur::DAY.0),
            value: *value,
            available_at: Ts(*available_at),
            segment,
        });
    }
    validate_series(&out).map_err(|index| format!("{} breaks order at row {index}", doc.id))?;
    Ok(out)
}

fn find_series<'d>(doc: &'d DailyDoc, code: &str) -> Option<&'d SeriesDoc> {
    doc.series.iter().find(|s| s.id == code)
}

/// The broad dollar: DTWEXB (segment 0) before the first DTWEXBGS observation day, then DTWEXBGS (segment 1);
/// `available_at` floored to stay non-decreasing (only ever a delay).
fn splice_dollar(doc: &DailyDoc) -> Result<Vec<DailyObservation>, String> {
    let current = find_series(doc, MacroSeriesKind::BroadDollar.code())
        .ok_or_else(|| format!("series {} missing", MacroSeriesKind::BroadDollar.code()))?;
    let current = parse_series(current, 1)?;
    let first_day = current.first().map_or(Ts(i64::MAX), |o| o.day);
    let mut out = match find_series(doc, LEGACY_DOLLAR) {
        Some(legacy) => parse_series(legacy, 0)?,
        None => Vec::new(),
    };
    out.retain(|o| o.day < first_day);
    out.extend(current);
    let mut floor = Ts(i64::MIN);
    for obs in &mut out {
        floor = floor.max(obs.available_at);
        obs.available_at = floor;
    }
    validate_series(&out).map_err(|index| format!("spliced dollar breaks order at row {index}"))?;
    Ok(out)
}

fn load_daily(root: &Path, window: (i64, i64)) -> Result<LoadedDaily, ReplayError> {
    let bytes = read_artifact(&root.join(MACRO_DIR).join(DAILY_FILE))?;
    let doc: DailyDoc = serde_json::from_slice(&bytes)?;
    if doc.schema != DAILY_SCHEMA {
        return Err(refuse(format!("daily schema {:?}", doc.schema)));
    }
    let from_day = window.0.saturating_sub(DAILY_LOOKBACK.0);
    let keep = |mut rows: Vec<DailyObservation>| {
        rows.retain(|o| o.day.0 >= from_day && o.available_at.0 <= window.1);
        rows
    };
    let mut set = MacroDailySet::default();
    for kind in MacroSeriesKind::ALL {
        let rows = match kind {
            MacroSeriesKind::BroadDollar => splice_dollar(&doc),
            _ => find_series(&doc, kind.code())
                .ok_or_else(|| format!("series {} missing", kind.code()))
                .and_then(|series| parse_series(series, 0)),
        }
        .map_err(refuse)?;
        let rows = keep(rows);
        match kind {
            MacroSeriesKind::Sp500 => set.sp500 = rows,
            MacroSeriesKind::Vix => set.vix = rows,
            MacroSeriesKind::Ust10y => set.ust10y = rows,
            MacroSeriesKind::BroadDollar => set.dollar = rows,
        }
    }
    let digest = compute_daily_digest(&set)?;
    Ok(LoadedDaily { set, digest })
}

pub(super) fn compute_daily_digest(set: &MacroDailySet) -> Result<Digest32, ReplayError> {
    let rows: Vec<(&str, i64, i64, i64, u8)> = MacroSeriesKind::ALL
        .into_iter()
        .flat_map(|kind| {
            let series = match kind {
                MacroSeriesKind::Sp500 => &set.sp500,
                MacroSeriesKind::Vix => &set.vix,
                MacroSeriesKind::Ust10y => &set.ust10y,
                MacroSeriesKind::BroadDollar => &set.dollar,
            };
            series
                .iter()
                .map(move |o| (kind.code(), o.day.0, o.value, o.available_at.0, o.segment))
        })
        .collect();
    Ok(canonical_digest(ARTIFACT_TAG, &("daily", rows))?)
}

#[derive(Debug, Deserialize)]
struct SurpriseRowDoc {
    kind: String,
    release_at_us: i64,
    status: String,
    direction: Option<String>,
    z_e8: Option<i64>,
}

#[derive(Debug, Deserialize)]
struct SurpriseDoc {
    schema: String,
    rows: Vec<SurpriseRowDoc>,
}

fn parse_direction(text: &str) -> Option<SurpriseDirection> {
    match text {
        "SUPPORTS_LONG" => Some(SurpriseDirection::SupportsLong),
        "SUPPORTS_SHORT" => Some(SurpriseDirection::SupportsShort),
        "NEUTRAL" => Some(SurpriseDirection::Neutral),
        "MIXED" => Some(SurpriseDirection::Mixed),
        _ => None,
    }
}

/// `MEASURED` rows of `doc` in `[from, window.1]` (module docs "Load checks"); an `UNMEASURED` row (§18-0 4
/// ABSTAIN) is never held (I13).
fn build_surprise_rows(
    doc: &SurpriseDoc,
    from: i64,
    window_end: i64,
) -> Result<Vec<SurpriseRow>, String> {
    let mut out = Vec::new();
    for (index, row) in doc.rows.iter().enumerate() {
        if row.status != "MEASURED" {
            continue;
        }
        if row.release_at_us < from || row.release_at_us > window_end {
            continue;
        }
        let kind = MacroEventKind::parse(&row.kind)
            .ok_or_else(|| format!("row {index}: kind {:?}", row.kind))?;
        let direction = row
            .direction
            .as_deref()
            .and_then(parse_direction)
            .ok_or_else(|| format!("row {index}: direction {:?}", row.direction))?;
        let z_e8 = row
            .z_e8
            .ok_or_else(|| format!("row {index}: MEASURED without z_e8"))?;
        out.push(SurpriseRow {
            kind,
            release_at: Ts(row.release_at_us),
            direction,
            z_e8,
        });
    }
    out.sort_by_key(|row| row.release_at);
    Ok(out)
}

fn load_surprise(root: &Path, window: (i64, i64)) -> Result<LoadedSurprise, ReplayError> {
    let bytes = read_artifact(&root.join(MACRO_DIR).join(SURPRISE_FILE))?;
    let doc: SurpriseDoc = serde_json::from_slice(&bytes)?;
    if doc.schema != SURPRISE_SCHEMA {
        return Err(refuse(format!("surprise schema {:?}", doc.schema)));
    }
    let from = window.0.saturating_sub(SURPRISE_LOOKBACK.0);
    let rows = build_surprise_rows(&doc, from, window.1).map_err(refuse)?;
    validate_surprise_series(&rows)
        .map_err(|index| refuse(format!("surprise breaks order at row {index}")))?;
    let digest_rows: Vec<(&str, i64, &str, i64)> = rows
        .iter()
        .map(|row| {
            let direction = match row.direction {
                SurpriseDirection::SupportsLong => "SUPPORTS_LONG",
                SurpriseDirection::SupportsShort => "SUPPORTS_SHORT",
                SurpriseDirection::Neutral => "NEUTRAL",
                SurpriseDirection::Mixed => "MIXED",
            };
            (row.kind.code(), row.release_at.0, direction, row.z_e8)
        })
        .collect();
    let digest = canonical_digest(ARTIFACT_TAG, &("surprise", digest_rows))?;
    Ok(LoadedSurprise { rows, digest })
}

impl MacroContext {
    /// The macro inputs `switches` read for the run window `[from, to)` (module docs).
    pub fn load(
        lake_root: &Path,
        switches: ContextSwitches,
        window: (i64, i64),
    ) -> Result<MacroContext, ReplayError> {
        Self::load_for_symbols(
            lake_root,
            switches,
            window,
            &crypto_domain::symbol::CORE_SYMBOLS,
        )
    }
    /// Load COT only for BTC/ETH present in this run; other symbols are structurally Missing.
    pub fn load_for_symbols(
        lake_root: &Path,
        switches: ContextSwitches,
        window: (i64, i64),
        symbols: &[crypto_domain::symbol::Symbol],
    ) -> Result<MacroContext, ReplayError> {
        Ok(MacroContext {
            data_axes: super::data_axes::SlowDataContext::load_for_symbols(
                lake_root, switches, window.1, symbols,
            )?,
            calendar: switches
                .event_window
                .then(|| load_calendar(lake_root, window))
                .transpose()?,
            daily: switches
                .macro_regime
                .then(|| load_daily(lake_root, window))
                .transpose()?,
            surprise: switches
                .macro_surprise
                .then(|| load_surprise(lake_root, window))
                .transpose()?,
        })
    }

    /// The D-30 windows active at `at` (empty with the calendar off).
    pub fn read_windows(&self, at: Ts) -> Vec<MacroWindow> {
        self.calendar.as_ref().map_or_else(Vec::new, |calendar| {
            evaluate_active_windows(&calendar.events, at, &EventWindowPolicy::D30)
        })
    }

    pub fn is_event_window(&self, at: Ts) -> bool {
        !self.read_windows(at).is_empty()
    }

    /// The regime at `at`; `None` = off or UNKNOWN.
    pub fn read_regime(&self, at: Ts) -> Option<MacroRegime> {
        let daily = self.daily.as_ref()?;
        evaluate_macro_regime(&daily.set, at, &RegimePolicy::INITIAL)
    }

    /// The active surprise at `at` (PLAN I38-f); `None` = off or no release inside its window.
    pub fn read_surprise(&self, at: Ts) -> Option<MacroSurprise> {
        let surprise = self.surprise.as_ref()?;
        evaluate_active_surprise(&surprise.rows, at, &SurprisePolicy::INITIAL)
    }

    /// Fingerprint section (module docs).
    pub fn identity(&self) -> MacroIdentity {
        let w = EventWindowPolicy::D30;
        let r = RegimePolicy::INITIAL;
        let minutes = |d: Dur| d.0 / Dur::MINUTE.0;
        let days = |d: Dur| d.0 / Dur::DAY.0;
        MacroIdentity {
            data_axes: self.data_axes.identity(),
            calendar: self.calendar.as_ref().map(|c| c.digest.to_hex()),
            windows_min: self
                .calendar
                .as_ref()
                .map(|_| [w.data_before, w.data_after, w.fomc_before, w.fomc_after].map(minutes)),
            daily: self.daily.as_ref().map(|d| d.digest.to_hex()),
            regime: self.daily.as_ref().map(|_| RegimeConstants {
                trend_window: r.trend_window,
                vix_high_e8: r.vix_high,
                vix_low_e8: r.vix_low,
                change_window: r.change_window,
                dollar_stress_bp: r.dollar_stress_bp,
                rates_stress_bp: r.rates_stress_bp,
                max_age_days: days(r.max_age),
                dollar_max_age_days: days(r.dollar_max_age),
            }),
            surprise: self.surprise.as_ref().map(|s| s.digest.to_hex()),
            surprise_horizon_min: self
                .surprise
                .as_ref()
                .map(|_| minutes(SurprisePolicy::INITIAL.post_release_horizon)),
        }
    }
}
