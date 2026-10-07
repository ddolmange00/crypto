//! Mark 1m sources, the judging basis of a minute, breach price and source hysteresis (STRATEGY
//! §9 EXEC-00 4 · 5 mark 원천 사슬; §3 OBS-07 MARK row; §6 MGMT-05 체결가; ARCHITECTURE §3-3 R3).
//! Pure, integer only. No IO.
//!
//! Basis of a minute ([`assess_minute`]), first present: S1 `MARK_WS` → S2 `MARK_SAMPLED`, judged
//! with S4 as the conservative union `PROT_UNION` when S4 is present (samples miss intra-bar
//! extremes) → S3 `MARK_OFFICIAL` → S4 `LAST_1M`. With none of the four the minute awaits its
//! sources until close + `late_window`, then it is `MARK_UNAVAILABLE` (new risk 0 + alert for the
//! symbol) and still awaits: a recovered source judges it later, in minute order (T129).
//!
//! Decisions (canon silent):
//! - Breach is a touch: long `low ≤ E_rt`, short `high ≥ E_rt` (the STOP_MARKET workingType=MARK
//!   trigger rule the canon models).
//! - `PROT_UNION` fills at the worse of the two breach prices (long lower).
//! - The first observed source is recorded at once (there is no earlier source to flap against);
//!   later changes need the new source to persist for `source_hysteresis`; a minute without any
//!   source is no observation (unavailability is its own signal).
use crypto_domain::num::{Dur, NumError, Px, Ts};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::{Side, Symbol};
use serde::{Deserialize, Serialize};

mod snapshot;

/// Protection-evaluator policy (STRATEGY §9 EXEC-00 5).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectionPolicy {
    /// S3 retro window and the MARK_UNAVAILABLE deadline after a minute's close: 60 s
    /// `# unverified initial` (EXEC-00 5 "마감 +60초").
    pub late_window: Dur,
    /// `ProtectionSourceChanged` hysteresis: 60 s `# unverified initial` (EXEC-00 5 "히스테리시스
    /// 60초").
    pub source_hysteresis: Dur,
    /// Most unjudged minutes a campaign's protection book keeps waiting for a source; older ones
    /// are evicted and surfaced (`BacklogEviction`, protection DEGRADED). 1440 (one day)
    /// `# unverified initial` — the canon gives no bound; one day fits a single REST backfill page
    /// of `klines` / `markPriceKlines` (`limit` max 1500 rows, Binance USDⓈ-M market data docs).
    pub max_backlog_minutes: u32,
}

impl ProtectionPolicy {
    pub const INITIAL: ProtectionPolicy = ProtectionPolicy {
        late_window: Dur(60_000_000),
        source_hysteresis: Dur(60_000_000),
        max_backlog_minutes: 1_440,
    };
}

/// Mark 1m OHLC of one source.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MarkBar {
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
}

impl MarkBar {
    /// `0 < low ≤ open, close ≤ high`.
    pub fn is_well_formed(&self) -> bool {
        self.low.0 > 0
            && self.low <= self.open.min(self.close)
            && self.high >= self.open.max(self.close)
    }
}

/// S3 official 1m bar with the instant it was received (the +60 s retro window reads it).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OfficialMark {
    pub bar: MarkBar,
    pub received_at: Ts,
}

/// Everything received so far for one mark minute `[open_time, open_time + 1m)` of a symbol.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MarkMinute {
    pub open_time: Ts,
    /// S1 WS `markPrice@1s`, 1 s aggregation.
    pub ws: Option<MarkBar>,
    /// S2 REST `premiumIndex` samples, sample extremes.
    pub sampled: Option<MarkBar>,
    /// S3 REST `markPriceKlines` 1m.
    pub official: Option<OfficialMark>,
    /// S4 REST `klines` last-trade 1m (`B_RECONSTRUCTED`).
    pub last: Option<MarkBar>,
}

impl MarkMinute {
    pub fn is_well_formed(&self) -> bool {
        [
            self.ws,
            self.sampled,
            self.official.map(|official| official.bar),
            self.last,
        ]
        .iter()
        .flatten()
        .all(MarkBar::is_well_formed)
    }
}

/// How a minute was judged (`PROT_UNION` = S2 ∨ S4).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum JudgeBasis {
    MarkWs,
    MarkSampled,
    ProtUnion,
    MarkOfficial,
    #[serde(rename = "LAST_1M")]
    Last1m,
}

impl JudgeBasis {
    /// Domain source tag (`PROT_UNION` is S2-led).
    pub fn mark_source(self) -> MarkSource {
        match self {
            JudgeBasis::MarkWs => MarkSource::MarkWs,
            JudgeBasis::MarkSampled | JudgeBasis::ProtUnion => MarkSource::MarkSampled,
            JudgeBasis::MarkOfficial => MarkSource::MarkOfficial,
            JudgeBasis::Last1m => MarkSource::Last1m,
        }
    }
}

/// Whether a minute can be judged now.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MinuteReadiness {
    Judgeable(JudgeBasis),
    /// No source yet, still inside close + `late_window`.
    Awaiting,
    /// No source at or after close + `late_window`: `MARK_UNAVAILABLE`.
    Unavailable,
}

/// Basis of the minute opening at `open_time` at `decision_at` (module doc).
pub fn assess_minute(
    minute: Option<&MarkMinute>,
    open_time: Ts,
    decision_at: Ts,
    policy: &ProtectionPolicy,
) -> Result<MinuteReadiness, NumError> {
    let basis = minute.and_then(|minute| {
        if minute.ws.is_some() {
            Some(JudgeBasis::MarkWs)
        } else if minute.sampled.is_some() {
            Some(match minute.last {
                Some(_) => JudgeBasis::ProtUnion,
                None => JudgeBasis::MarkSampled,
            })
        } else if minute
            .official
            .is_some_and(|official| official.received_at <= decision_at)
        {
            Some(JudgeBasis::MarkOfficial)
        } else if minute.last.is_some() {
            Some(JudgeBasis::Last1m)
        } else {
            None
        }
    });
    if let Some(basis) = basis {
        return Ok(MinuteReadiness::Judgeable(basis));
    }
    let deadline = open_time
        .checked_add(Dur::MINUTE)?
        .checked_add(policy.late_window)?;
    Ok(if decision_at >= deadline {
        MinuteReadiness::Unavailable
    } else {
        MinuteReadiness::Awaiting
    })
}

/// A breach of the `E_rt` line in one minute.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Breach {
    /// MGMT-05 체결가 before the pessimistic slip: long `min(E_rt, open)`, short `max(E_rt, open)`.
    pub px: Px,
    /// The bar opened beyond the line (gap): the fill lands beyond E (`PROTECTION_SLIPPAGE_EXCESS`
    /// input, T46).
    pub beyond_stop: bool,
}

/// Breach of `stop` by one bar (touch rule, module decisions).
pub fn evaluate_breach(side: Side, stop: Px, bar: &MarkBar) -> Option<Breach> {
    match side {
        Side::Long if bar.low <= stop => Some(Breach {
            px: stop.min(bar.open),
            beyond_stop: bar.open < stop,
        }),
        Side::Short if bar.high >= stop => Some(Breach {
            px: stop.max(bar.open),
            beyond_stop: bar.open > stop,
        }),
        _ => None,
    }
}

fn worse(side: Side, a: Breach, b: Breach) -> Breach {
    let a_worse = match side {
        Side::Long => a.px <= b.px,
        Side::Short => a.px >= b.px,
    };
    if a_worse { a } else { b }
}

/// Breach of `stop` in `minute` read with `basis` (`PROT_UNION`: either S2 or S4, the worse
/// price).
pub fn evaluate_basis_breach(
    side: Side,
    stop: Px,
    minute: &MarkMinute,
    basis: JudgeBasis,
) -> Option<Breach> {
    let read = |bar: Option<MarkBar>| bar.and_then(|bar| evaluate_breach(side, stop, &bar));
    match basis {
        JudgeBasis::MarkWs => read(minute.ws),
        JudgeBasis::MarkSampled => read(minute.sampled),
        JudgeBasis::ProtUnion => match (read(minute.sampled), read(minute.last)) {
            (Some(a), Some(b)) => Some(worse(side, a, b)),
            (a, b) => a.or(b),
        },
        JudgeBasis::MarkOfficial => read(minute.official.map(|official| official.bar)),
        JudgeBasis::Last1m => read(minute.last),
    }
}

/// The source the minute was judged with at its close (the hysteresis observation).
pub fn observed_source(minute: &MarkMinute) -> Option<MarkSource> {
    if minute.ws.is_some() {
        Some(MarkSource::MarkWs)
    } else if minute.sampled.is_some() {
        Some(MarkSource::MarkSampled)
    } else if minute.official.is_some() {
        Some(MarkSource::MarkOfficial)
    } else if minute.last.is_some() {
        Some(MarkSource::Last1m)
    } else {
        None
    }
}

/// Ledger row of a source transition (EXEC-00 5 "원천 전이만 기록").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectionSourceChanged {
    pub symbol: Symbol,
    pub from: Option<MarkSource>,
    pub to: MarkSource,
    pub at: Ts,
}

/// Recorded mark source of one symbol with its pending candidate.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct MarkSourceTracker {
    pub recorded: Option<MarkSource>,
    pub candidate: Option<(MarkSource, Ts)>,
}

impl MarkSourceTracker {
    /// Next tracker after observing `observed` at `at`, and the transition to record, if any
    /// (module decisions).
    pub fn update(
        &self,
        symbol: Symbol,
        observed: Option<MarkSource>,
        at: Ts,
        policy: &ProtectionPolicy,
    ) -> Result<(MarkSourceTracker, Option<ProtectionSourceChanged>), NumError> {
        let Some(observed) = observed else {
            return Ok((*self, None));
        };
        let change = |from| {
            let event = ProtectionSourceChanged {
                symbol,
                from,
                to: observed,
                at,
            };
            let tracker = MarkSourceTracker {
                recorded: Some(observed),
                candidate: None,
            };
            (tracker, Some(event))
        };
        match (self.recorded, self.candidate) {
            (None, _) => Ok(change(None)),
            (Some(recorded), _) if recorded == observed => Ok((
                MarkSourceTracker {
                    recorded: Some(recorded),
                    candidate: None,
                },
                None,
            )),
            (Some(recorded), Some((candidate, since))) if candidate == observed => {
                if at.duration_since(since)? >= policy.source_hysteresis {
                    Ok(change(Some(recorded)))
                } else {
                    Ok((*self, None))
                }
            }
            (Some(recorded), _) => Ok((
                MarkSourceTracker {
                    recorded: Some(recorded),
                    candidate: Some((observed, at)),
                },
                None,
            )),
        }
    }
}
