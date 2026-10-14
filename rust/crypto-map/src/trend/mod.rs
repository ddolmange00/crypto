//! Trend 5 states per timeframe (STRATEGY §4 STATE-01 · STATE-02; PLAN I25 C40-07 · C40-09; T76 ·
//! T29b). Pure functions over the confirmed bars of one TF: [`assess_trend`] reads the prefix of
//! `bars` closed by `decision_at` (nothing later is read, so appending a bar after `T` never
//! changes the reading at `T`), and returns ① direction, the swing structure and legs, and ③ health.
//! ② location ([`location::compute_location`]), ④ maturity ([`maturity::evaluate_maturity`]) and
//! ⑤ hazard ([`evaluate_hazard`]) take the inputs other modules own (views, cost, LSM phase).
//! Regime (TREND/RANGE/TRANSITION of Arm A `conditions.py:747-`) is an overlay and is not built here.
//!
//! ① Direction (canon: EMA20/50 order ∧ ATR-normalised slope sign must agree, plus confirmed swing
//! structure). Three readings vote Up / Down / flat: the warmed EMA order (a tie is flat), the sign
//! of the least-squares slope over `slope_bars` divided by ATR_TF (zero is flat), and the latest
//! swing pattern (HH∧HL up, LH∧LL down, mixed = flat).
//! - `UNKNOWN`: any reading is unmeasurable — fewer contiguous closes than
//!   `ema_warmup_factor × ema_slow` or `slope_bars`, no ATR_TF, or fewer than two confirmed highs
//!   and two confirmed lows.
//! - `UP` / `DOWN`: all three readings agree.
//! - `TRANSITION`: the readings contain both Up and Down — the EMA order against the slope sign
//!   (the FX-0918-A D1 case, v3.1 §I-1a: EMA20 > EMA50 with a negative slope) or both against the
//!   swing pattern.
//! - `RANGE`: no Up-vs-Down conflict but not all three agree (a flat reading or a mixed pattern).
//!   Decision (canon silent): RANGE and TRANSITION are separated by conflict, not by a slope
//!   magnitude, so no flat-slope threshold is introduced (none exists in the canon or Arm A).
//!
//! Decisions (canon silent), besides those in the submodules:
//! - EMA, slope and ER read the trailing run of closes, where a hole of at most
//!   `max_bridged_gap_bars` missing bars does not cut the run (no bar is synthesised; engine v59,
//!   [`compute_tail_start`]); ATR_TF is [`compute_wilder_atr`] with `map.atr` on the whole prefix
//!   (it skips holes). W1 EMAs warm up over `w1_ema_warmup_factor × period` closes.
//! - The slope is linear least squares on closes (Arm A `indicators.py` `normalized_slope`), not
//!   the Arm A log-price regression: the kernel has no `ln` (ARCHITECTURE §5-4) and only the sign is
//!   used.
//! - ③ health, ④ maturity and ② `near_major` are measured against the structure side, which
//!   persists through a TRANSITION flicker (T76); without a side they are UNKNOWN / false.
//! - ⑤ hazard: the derivatives-skew auxiliary (OI · funding) is left out — OPEN_INTEREST and funding
//!   are MISSING in the H1 capability tier (OBS-07).
use std::cmp::Ordering;

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::level::LsmPhase;
use crypto_domain::num::{NumError, Px, Ts};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Direction, Hazard, Health, Location, Maturity, TrendContext};

use crate::alignment::MapFrame;
use crate::atr::{AtrError, compute_wilder_atr};
use crate::policy::{MapPolicy, TrendPolicy};

pub mod health;
pub mod indicators;
pub mod location;
pub mod maturity;
pub mod swings;

use health::{HealthReadings, compute_health_readings, evaluate_health};
use indicators::{compute_ls_slope, compute_warmed_ema};
use swings::{LegState, StructureFlip, StructureState, SwingPattern};
use swings::{build_structure, compute_leg_state, compute_runs};

/// Why a trend reading was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum TrendError {
    #[error("bar {index} is not a finalized {tf:?} bar (closed-bar contract)")]
    Bar { index: usize, tf: Tf },
    #[error("bar {index} opens before the previous bar closes (disorder or overlap)")]
    Disorder { index: usize },
    #[error("policy has no {what} for {tf:?}")]
    PolicyUndefined { what: &'static str, tf: Tf },
    #[error("{rule}")]
    Input { rule: &'static str },
    #[error(transparent)]
    Atr(#[from] AtrError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

/// Side of a swing structure.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum TrendSide {
    Up,
    Down,
}

impl TrendSide {
    pub const fn direction(self) -> Direction {
        match self {
            TrendSide::Up => Direction::Up,
            TrendSide::Down => Direction::Down,
        }
    }
}

/// The ① readings.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DirectionReadings {
    pub ema_fast: Option<f64>,
    pub ema_slow: Option<f64>,
    /// Least-squares slope per bar / ATR_TF.
    pub slope_atr_per_bar: Option<f64>,
    pub pattern: Option<SwingPattern>,
}

/// One TF's trend reading at `decision_at`.
#[derive(Debug, Clone, PartialEq)]
pub struct TfTrend {
    pub tf: Tf,
    pub decision_at: Ts,
    /// Close time of the last bar read (`None` for no bar).
    pub last_bar_close: Option<Ts>,
    /// Close price of the last bar read (the reference price of ② on the card sTF).
    pub last_close: Option<Px>,
    /// ATR_TF at the last bar (= `A_s` on the card sTF).
    pub atr: Option<f64>,
    pub direction: Direction,
    pub readings: DirectionReadings,
    pub structure: StructureState,
    pub legs: Option<LegState>,
    pub health: Health,
    pub health_readings: HealthReadings,
}

/// ① + structure + legs + ③ of `bars` (confirmed bars of `tf`, ascending) at `decision_at`.
pub fn assess_trend(
    tf: Tf,
    bars: &[Bar],
    decision_at: Ts,
    map: &MapPolicy,
    policy: &TrendPolicy,
) -> Result<TfTrend, TrendError> {
    let undefined = |what| TrendError::PolicyUndefined { what, tf };
    let k = map.pivot_k.get(tf).ok_or(undefined("map.pivot_k"))?;
    let slope_bars = policy.slope_bars.get(tf).ok_or(undefined("slope_bars"))?;
    let bars = select_confirmed_prefix(bars, tf, decision_at)?;
    let atr = compute_wilder_atr(bars, map.atr_period)?;
    let tail_start = compute_tail_start(bars, policy.max_bridged_gap_bars)?;
    let warmup = if tf == Tf::W1 {
        policy.w1_ema_warmup_factor
    } else {
        policy.ema_warmup_factor
    };
    let tail_px: Vec<Px> = bars[tail_start..].iter().map(|bar| bar.close).collect();
    let tail: Vec<f64> = tail_px.iter().map(|close| close.to_f64()).collect();
    let structure = build_structure(bars, usize::try_from(k).unwrap_or(usize::MAX))?;
    let readings = DirectionReadings {
        ema_fast: compute_warmed_ema(&tail, policy.ema_fast, warmup),
        ema_slow: compute_warmed_ema(&tail, policy.ema_slow, warmup),
        slope_atr_per_bar: compute_ls_slope(&tail, slope_bars)
            .zip(atr)
            .map(|(slope, atr)| slope / atr),
        pattern: structure.pattern,
    };
    let legs = compute_leg_state(bars, &structure)?;
    let health_readings =
        compute_health_readings(bars, &tail_px, &structure, legs.as_ref(), policy)?;
    Ok(TfTrend {
        tf,
        decision_at,
        last_bar_close: bars.last().map(Bar::close_time).transpose()?,
        last_close: bars.last().map(|bar| bar.close),
        atr,
        direction: evaluate_direction(&readings),
        readings,
        structure,
        legs,
        health: evaluate_health(&health_readings),
        health_readings,
    })
}

/// Start of the trailing close run: contiguous runs separated by a hole of at most `max_gap`
/// missing bars of a fixed-interval TF are read as one run (module doc); MO1 (no fixed interval)
/// never bridges.
pub fn compute_tail_start(bars: &[Bar], max_gap: u32) -> Result<usize, TrendError> {
    let runs = compute_runs(bars)?;
    let Some(&(mut start, _)) = runs.last() else {
        return Ok(0);
    };
    for pair in runs.windows(2).rev() {
        let (before, after) = (pair[0], pair[1]);
        if after.0 != start {
            break;
        }
        let (last, next) = (&bars[before.1 - 1], &bars[after.0]);
        let Some(interval) = last.tf.fixed_interval() else {
            break;
        };
        let hole = next.open_time.0 - last.close_time()?.0;
        if interval.0 <= 0 || hole % interval.0 != 0 || hole / interval.0 > i64::from(max_gap) {
            break;
        }
        start = before.0;
    }
    Ok(start)
}

/// The bars closed by `decision_at` (a prefix: bars ascend), validated.
fn select_confirmed_prefix(bars: &[Bar], tf: Tf, decision_at: Ts) -> Result<&[Bar], TrendError> {
    let mut previous_close: Option<Ts> = None;
    for (index, bar) in bars.iter().enumerate() {
        let close = bar.close_time()?;
        if close > decision_at {
            return Ok(&bars[..index]);
        }
        if bar.tf != tf || !bar.finalized {
            return Err(TrendError::Bar { index, tf });
        }
        if previous_close.is_some_and(|previous| bar.open_time < previous) {
            return Err(TrendError::Disorder { index });
        }
        previous_close = Some(close);
    }
    Ok(bars)
}

/// D-1 ①: the side the EMA order and the slope of `readings` agree on; `None` when either is
/// missing or flat, or they disagree (no lean).
pub fn read_ema_slope_lean(
    ema_fast: Option<f64>,
    ema_slow: Option<f64>,
    slope_atr_per_bar: Option<f64>,
) -> Option<TrendSide> {
    let (fast, slow, slope) = (ema_fast?, ema_slow?, slope_atr_per_bar?);
    let side = |ordering: Ordering| match ordering {
        Ordering::Greater => Some(TrendSide::Up),
        Ordering::Less => Some(TrendSide::Down),
        Ordering::Equal => None,
    };
    let order = side(fast.total_cmp(&slow))?;
    (side(slope.total_cmp(&0.0))? == order).then_some(order)
}

/// Module-doc ① rule.
pub fn evaluate_direction(readings: &DirectionReadings) -> Direction {
    let (Some(fast), Some(slow), Some(slope), Some(pattern)) = (
        readings.ema_fast,
        readings.ema_slow,
        readings.slope_atr_per_bar,
        readings.pattern,
    ) else {
        return Direction::Unknown;
    };
    let vote = |ordering: Ordering| match ordering {
        Ordering::Greater => Some(TrendSide::Up),
        Ordering::Less => Some(TrendSide::Down),
        Ordering::Equal => None,
    };
    let structure = match pattern {
        SwingPattern::Up => Some(TrendSide::Up),
        SwingPattern::Down => Some(TrendSide::Down),
        SwingPattern::Mixed => None,
    };
    let votes = [
        vote(fast.total_cmp(&slow)),
        vote(slope.total_cmp(&0.0)),
        structure,
    ];
    let has = |side| votes.contains(&Some(side));
    match (has(TrendSide::Up), has(TrendSide::Down)) {
        (true, true) => Direction::Transition,
        _ if votes.iter().all(|vote| *vote == votes[0]) => {
            votes[0].map_or(Direction::Range, TrendSide::direction)
        }
        _ => Direction::Range,
    }
}

/// LSM state of the defending HL (up) / LH (down) zone (STATE-01 ⑤), supplied by the LSM owner
/// (PLAN I24) for the view [`location::select_defense_view`] names.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DefenseZoneState {
    pub phase: LsmPhase,
    /// An ACCEPT against the trend on that zone (STATE-02 `original_thesis_invalid`).
    pub opposite_accept: bool,
}

/// ⑤ level grammar: opposite ACCEPT → CONFIRMED, BROKEN_PROV → HIGH, TESTING → RISING, else (or no
/// defending zone) LOW.
pub fn evaluate_hazard(defense: Option<DefenseZoneState>) -> Hazard {
    match defense {
        Some(zone) if zone.opposite_accept => Hazard::Confirmed,
        Some(zone) if zone.phase == LsmPhase::BrokenProv => Hazard::High,
        Some(zone) if zone.phase == LsmPhase::Testing => Hazard::Rising,
        _ => Hazard::Low,
    }
}

/// STATE-02 transition events — three distinct outputs, never merged.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TransitionEvents {
    /// ③ = WEAKENING.
    pub continuation_weakened: bool,
    /// The opposite structure confirmed at the last bar read (fires once, at its `available_at`);
    /// the persistent origin stays in `StructureState::flip`.
    pub opposite_structure_confirmed: Option<StructureFlip>,
    /// ACCEPT against the trend on the defending zone.
    pub original_thesis_invalid: bool,
}

pub fn build_transition_events(
    trend: &TfTrend,
    defense: Option<DefenseZoneState>,
) -> TransitionEvents {
    let opposite = trend
        .structure
        .flip
        .filter(|flip| flip.opposite && trend.last_bar_close == Some(flip.available_at));
    TransitionEvents {
        continuation_weakened: trend.health == Health::Weakening,
        opposite_structure_confirmed: opposite,
        original_thesis_invalid: defense.is_some_and(|zone| zone.opposite_accept),
    }
}

/// The domain `TrendContext` (ARCHITECTURE §2) of `trend`'s TF.
pub fn build_trend_context(
    trend: &TfTrend,
    location: Location,
    maturity: Maturity,
    hazard: Hazard,
    frame: &MapFrame,
) -> TrendContext {
    TrendContext {
        tf: trend.tf,
        direction: trend.direction,
        location,
        health: trend.health,
        maturity,
        hazard,
        map_bias: frame.map_bias,
        map_bias_source: frame.map_bias_source,
        flow: frame.flow,
    }
}
