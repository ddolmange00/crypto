use super::{Rows, axes, refuse};
use crate::replay::{ReplayError, context::*};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_scenario::macro_ctx::*;
use serde::{Deserialize, Serialize};

type EventRow = (Ts, String, Ts);
type DailyRow = (Ts, i64, Ts, u8);
type SurpriseEntry = (String, Ts, String, i64);
#[derive(Serialize)]
pub(super) struct MacroCapture<'a> {
    calendar: Option<CalendarCapture<'a>>,
    daily: Option<DailyCapture<'a>>,
    surprise: Option<SurpriseCapture<'a>>,
    data_axes: axes::CaptureSlow<'a>,
}
#[derive(Serialize)]
struct CalendarCapture<'a> {
    coverage: (Ts, Ts),
    digest: Digest32,
    events: Rows<'a, ScheduledMacroEvent, EventRow>,
}
#[derive(Serialize)]
struct DailyCapture<'a> {
    digest: Digest32,
    sp500: Rows<'a, DailyObservation, DailyRow>,
    vix: Rows<'a, DailyObservation, DailyRow>,
    ust10y: Rows<'a, DailyObservation, DailyRow>,
    dollar: Rows<'a, DailyObservation, DailyRow>,
}
#[derive(Serialize)]
struct SurpriseCapture<'a> {
    digest: Digest32,
    rows: Rows<'a, SurpriseRow, SurpriseEntry>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Snapshot {
    calendar: Option<CalendarSnapshot>,
    daily: Option<DailySnapshot>,
    surprise: Option<SurpriseSnapshot>,
    data_axes: axes::SnapshotSlow,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CalendarSnapshot {
    coverage: (Ts, Ts),
    digest: Digest32,
    events: Vec<EventRow>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DailySnapshot {
    digest: Digest32,
    sp500: Vec<DailyRow>,
    vix: Vec<DailyRow>,
    ust10y: Vec<DailyRow>,
    dollar: Vec<DailyRow>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SurpriseSnapshot {
    digest: Digest32,
    rows: Vec<SurpriseEntry>,
}

fn daily_row(row: &DailyObservation) -> DailyRow {
    (row.day, row.value, row.available_at, row.segment)
}
fn direction(d: SurpriseDirection) -> &'static str {
    match d {
        SurpriseDirection::SupportsLong => "SUPPORTS_LONG",
        SurpriseDirection::SupportsShort => "SUPPORTS_SHORT",
        SurpriseDirection::Neutral => "NEUTRAL",
        SurpriseDirection::Mixed => "MIXED",
    }
}
impl<'a> MacroCapture<'a> {
    pub(super) fn capture(c: &'a MacroContext) -> Self {
        Self {
            calendar: c.calendar.as_ref().map(|c| CalendarCapture {
                coverage: c.coverage,
                digest: c.digest,
                events: Rows {
                    rows: &c.events,
                    project: |r| (r.release_at, r.kind.code().into(), r.available_at),
                },
            }),
            daily: c.daily.as_ref().map(|d| DailyCapture {
                digest: d.digest,
                sp500: Rows {
                    rows: &d.set.sp500,
                    project: daily_row,
                },
                vix: Rows {
                    rows: &d.set.vix,
                    project: daily_row,
                },
                ust10y: Rows {
                    rows: &d.set.ust10y,
                    project: daily_row,
                },
                dollar: Rows {
                    rows: &d.set.dollar,
                    project: daily_row,
                },
            }),
            surprise: c.surprise.as_ref().map(|s| SurpriseCapture {
                digest: s.digest,
                rows: Rows {
                    rows: &s.rows,
                    project: |r| {
                        (
                            r.kind.code().into(),
                            r.release_at,
                            direction(r.direction).into(),
                            r.z_e8,
                        )
                    },
                },
            }),
            data_axes: axes::CaptureSlow::capture(&c.data_axes),
        }
    }
}
impl Snapshot {
    pub(super) fn restore(
        self,
        switches: ContextSwitches,
        window: (Ts, Ts),
        symbols: &[Symbol],
    ) -> Result<MacroContext, ReplayError> {
        if self.calendar.is_some() != switches.event_window
            || self.daily.is_some() != switches.macro_regime
            || self.surprise.is_some() != switches.macro_surprise
        {
            return Err(refuse("macro owner switches differ"));
        }
        let calendar = self.calendar.map(|c| c.restore(window)).transpose()?;
        let daily = self.daily.map(|d| d.restore(window)).transpose()?;
        let surprise = self.surprise.map(|s| s.restore(window)).transpose()?;
        Ok(MacroContext {
            calendar,
            daily,
            surprise,
            data_axes: self.data_axes.restore(switches, window.1, symbols)?,
        })
    }
}
impl CalendarSnapshot {
    fn restore(self, window: (Ts, Ts)) -> Result<macro_ctx::LoadedCalendar, ReplayError> {
        let events = self
            .events
            .into_iter()
            .map(|(release_at, kind, available_at)| {
                Ok(ScheduledMacroEvent {
                    release_at,
                    kind: MacroEventKind::parse(&kind).ok_or_else(|| refuse("macro event kind"))?,
                    available_at,
                })
            })
            .collect::<Result<Vec<_>, ReplayError>>()?;
        validate_calendar(&events, &EventWindowPolicy::D30).map_err(refuse)?;
        let policy = EventWindowPolicy::D30;
        let earliest = window
            .0
            .0
            .saturating_sub(policy.fomc_after.0.max(policy.data_after.0));
        if self.coverage.0 > window.0
            || self.coverage.1 < window.1
            || self.coverage.0 > self.coverage.1
            || events
                .iter()
                .any(|e| e.available_at > window.1 || e.release_at.0 < earliest)
        {
            return Err(refuse("original calendar coverage/window"));
        }
        let rows: Vec<_> = events
            .iter()
            .map(|e| (e.release_at.0, e.kind.code(), e.available_at.0))
            .collect();
        if canonical_digest(macro_ctx::ARTIFACT_TAG, &("calendar", rows))? != self.digest {
            return Err(refuse("original calendar digest"));
        }
        Ok(macro_ctx::LoadedCalendar {
            coverage: self.coverage,
            digest: self.digest,
            events,
        })
    }
}
impl DailySnapshot {
    fn restore(self, window: (Ts, Ts)) -> Result<macro_ctx::LoadedDaily, ReplayError> {
        let restore = |rows: Vec<DailyRow>| -> Result<Vec<DailyObservation>, ReplayError> {
            let rows: Vec<_> = rows
                .into_iter()
                .map(|(day, value, available_at, segment)| DailyObservation {
                    day,
                    value,
                    available_at,
                    segment,
                })
                .collect();
            validate_series(&rows).map_err(|i| refuse(format!("daily order at {i}")))?;
            if rows.iter().any(|r| {
                r.available_at > window.1
                    || r.day.0 < window.0.0.saturating_sub(macro_ctx::DAILY_LOOKBACK.0)
            }) {
                return Err(refuse("original daily window"));
            }
            Ok(rows)
        };
        let set = MacroDailySet {
            sp500: restore(self.sp500)?,
            vix: restore(self.vix)?,
            ust10y: restore(self.ust10y)?,
            dollar: restore(self.dollar)?,
        };
        if macro_ctx::compute_daily_digest(&set)? != self.digest {
            return Err(refuse("original daily digest"));
        }
        Ok(macro_ctx::LoadedDaily {
            set,
            digest: self.digest,
        })
    }
}
impl SurpriseSnapshot {
    fn restore(self, window: (Ts, Ts)) -> Result<macro_ctx::LoadedSurprise, ReplayError> {
        let rows = self
            .rows
            .into_iter()
            .map(|(kind, release_at, code, z_e8)| {
                let direction = match code.as_str() {
                    "SUPPORTS_LONG" => SurpriseDirection::SupportsLong,
                    "SUPPORTS_SHORT" => SurpriseDirection::SupportsShort,
                    "NEUTRAL" => SurpriseDirection::Neutral,
                    "MIXED" => SurpriseDirection::Mixed,
                    _ => return Err(refuse("surprise direction")),
                };
                Ok(SurpriseRow {
                    kind: MacroEventKind::parse(&kind)
                        .ok_or_else(|| refuse("surprise event kind"))?,
                    release_at,
                    direction,
                    z_e8,
                })
            })
            .collect::<Result<Vec<_>, ReplayError>>()?;
        validate_surprise_series(&rows).map_err(|i| refuse(format!("surprise order at {i}")))?;
        if rows.iter().any(|r| {
            r.release_at > window.1
                || r.release_at.0 < window.0.0.saturating_sub(macro_ctx::SURPRISE_LOOKBACK.0)
        }) {
            return Err(refuse("original surprise window"));
        }
        let values: Vec<_> = rows
            .iter()
            .map(|r| {
                (
                    r.kind.code(),
                    r.release_at.0,
                    direction(r.direction),
                    r.z_e8,
                )
            })
            .collect();
        if canonical_digest(macro_ctx::ARTIFACT_TAG, &("surprise", values))? != self.digest {
            return Err(refuse("original surprise digest"));
        }
        Ok(macro_ctx::LoadedSurprise {
            rows,
            digest: self.digest,
        })
    }
}
